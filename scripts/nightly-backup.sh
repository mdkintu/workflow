#!/usr/bin/env bash
# Nightly backups, encrypted and copied off the server (ADR-25, docs/runbook-backup.md).
#
#   scripts/nightly-backup.sh setup         connect the off-site storage, then test everything
#   scripts/nightly-backup.sh alerts        add or change where failures are reported
#   scripts/nightly-backup.sh backup        back up now (the nightly timer runs this)
#   scripts/nightly-backup.sh status        the last result, the next run and what's stored
#   scripts/nightly-backup.sh test-restore  restore the newest backup into a throwaway database
#                                           and check it; the live data isn't touched
#   scripts/nightly-backup.sh restore [ID]  put a backup (or a local .dump file) back live
#   scripts/nightly-backup.sh schedule      turn on the nightly timer (setup does this too)
#
# The storage details are in .env.backup, which only its owner can read. They aren't in .env
# because the app's containers are given everything in .env and never need them.
#
# shellcheck disable=SC2016  # $VARS in single quotes are for the shell inside the container
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."

RESTIC_IMAGE=restic/restic:0.19.1
CONFIG=.env.backup
export COMPOSE_PROGRESS=quiet

say() { printf '==> %s\n' "$*"; }
die() { printf 'STOPPED: %s\n' "$*" >&2; exit 1; }

# setting FILE NAME: one value from an env file, read as text and never run as code.
setting() { [ ! -f "$1" ] || sed -n "s/^$2=//p" "$1" | tail -n 1; }

BACKUP_DIR="$(setting .env BACKUP_DIR)"
mkdir -p "${BACKUP_DIR:=./backups}/nightly"
BACKUP_DIR="$(cd "$BACKUP_DIR" && pwd)"

# Set only while there is something to undo, or to report, if the script stops early.
TEST_ID="" NEW_CONFIG="" ALERT="" SITE_STOPPED=""
finish() {
  local code=$?
  if [ -n "$TEST_ID" ]; then
    docker rm -fv "$TEST_ID" >/dev/null 2>&1 || true
    docker volume rm -f "$TEST_ID" >/dev/null 2>&1 || true
  fi
  [ -z "$NEW_CONFIG" ] || rm -f "$NEW_CONFIG"
  rm -f "$BACKUP_DIR"/nightly/*.part
  [ -z "$SITE_STOPPED" ] || docker compose up -d web worker beat || true
  if [ -n "$ALERT" ] && [ "$code" -ne 0 ]; then ping_monitor /fail; fi
}
trap finish EXIT
trap 'exit 143' TERM INT HUP

# Tells the outside monitor how it went. It alerts on /fail, and also when no ping arrives at
# all, which is the only way to hear about a server that is down. It is sent no data.
ping_monitor() {
  local url
  url="$(setting "$CONFIG" BACKUP_PING_URL)"
  [ -z "$url" ] || curl -fsS -m 15 --retry 3 -o /dev/null "$url$1" ||
    echo "Couldn't reach the backup monitor." >&2
}

# restic [docker options...] -- [restic arguments...]
# The fixed hostname matters: old backups are thinned out per host, and Docker would otherwise
# invent a new one every night, so nothing would ever be deleted.
restic() {
  local options=()
  while [ "$1" != -- ]; do options+=("$1"); shift; done
  shift
  ${LIMIT:+timeout "$LIMIT"} docker run --rm --hostname workflow --env-file "$CONFIG" \
    -v workflow-backup-cache:/root/.cache/restic "${options[@]}" "$RESTIC_IMAGE" "$@"
}

container() { docker compose ps -aq "$1" | head -n 1; }

# Keeps a backup and a restore from running at the same time.
lock() {
  exec 9>"$BACKUP_DIR/.lock"
  flock -n 9 || die "another backup or restore is still running."
}

need_off_site() {
  [ -f "$CONFIG" ] || die "off-site storage isn't set up. Run: scripts/nightly-backup.sh setup"
}

# --- backup ---

backup() {
  lock
  ALERT=1
  ping_monitor /start

  # An empty database means something is wrong here. Night after night, backups of it would
  # push the good ones out.
  local businesses
  businesses="$(docker compose exec -T db sh -c \
    'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "select count(*) from organisations_organisation"' \
    </dev/null)"
  [ "$businesses" -gt 0 ] || die "this database has no businesses in it. On a new server, restore first."

  say "Copying the database"
  local dump
  dump="$BACKUP_DIR/nightly/db-$(date +%Y%m%d-%H%M%S).dump"
  # -Z0: left uncompressed so that only what changed is sent. It's compressed before it goes.
  docker compose exec -T db sh -c 'exec pg_dump -Fc -Z0 -U "$POSTGRES_USER" "$POSTGRES_DB"' \
    </dev/null >"$dump.part"
  mv "$dump.part" "$dump"
  find "$BACKUP_DIR/nightly" -name 'db-*.dump*' -mtime +6 -delete

  if [ -f "$CONFIG" ]; then
    send_off_site "$dump"
    # Once a month, prove that the newest backup really restores.
    if [ -z "$(find "$BACKUP_DIR" -maxdepth 1 -name last-restore-test -mtime -30)" ]; then
      test_restore
    fi
    say "Backup finished: a copy is off-site"
  else
    say "Backup finished, but only on this server. Off-site storage isn't set up yet."
  fi
  ping_monitor ""
  ALERT=""
}

# The database was copied first, so every photo it mentions is already on disk by now.
send_off_site() {
  local web
  web="$(container web)"
  [ -n "$web" ] || die "the web container is missing, so the photos can't be read."
  say "Encrypting the database and photos and sending them off-site"
  restic -- unlock --quiet # clears a lock left by a power cut; a live one is kept
  restic --volumes-from "$web:ro" -v "$1:/backup/db.dump:ro" -- backup --quiet /backup /data/media
  restic -- forget --quiet --group-by host --keep-daily 7 --keep-weekly 4 --keep-monthly 6 --prune
}

# --- restore ---

test_restore() {
  need_off_site
  local image tries=0 counts missing businesses people tasks photos
  image="$(docker inspect --format '{{.Config.Image}}' "$(container db)")"
  TEST_ID="workflow-restore-test-$$"

  say "Test restore: fetching the newest backup"
  docker volume create "$TEST_ID" >/dev/null
  restic -v "$TEST_ID:/restore" -- restore latest --quiet --target /restore

  say "Test restore: loading it into a throwaway database"
  docker run -d --name "$TEST_ID" --network none -e POSTGRES_PASSWORD=unused \
    -v "$TEST_ID:/restore:ro" "$image" >/dev/null
  # Over TCP: on its first start the image answers on its socket, then restarts.
  until docker exec "$TEST_ID" pg_isready -q -h 127.0.0.1 -U postgres; do
    tries=$((tries + 1))
    [ "$tries" -lt 90 ] || die "the throwaway database didn't start."
    sleep 1
  done
  docker exec "$TEST_ID" createdb -U postgres -T template0 restored
  docker exec "$TEST_ID" pg_restore -U postgres --no-owner --exit-on-error -d restored \
    /restore/backup/db.dump

  counts="$(docker exec "$TEST_ID" psql -X -U postgres -d restored -AtF ' ' -c '
    select (select count(*) from organisations_organisation), (select count(*) from accounts_user),
           (select count(*) from tasks_task), (select count(*) from tasks_taskphoto)')"
  missing="$(docker exec "$TEST_ID" sh -c '
    psql -X -U postgres -d restored -Atc \
      "select file from tasks_taskphoto union select thumb from tasks_taskphoto" |
    while IFS= read -r file; do
      [ -z "$file" ] || [ -s "/restore/data/media/$file" ] || echo "$file"
    done' | wc -l)"
  read -r businesses people tasks photos <<<"$counts"
  [ "$businesses" -gt 0 ] && [ "$people" -gt 0 ] || die "the restored database is empty."
  [ "$missing" -eq 0 ] || die "$missing photo files are missing from the backup."

  docker rm -fv "$TEST_ID" >/dev/null
  docker volume rm "$TEST_ID" >/dev/null
  TEST_ID=""
  touch "$BACKUP_DIR/last-restore-test"
  say "Test restore passed. Businesses: $businesses, people: $people, tasks: $tasks, photos: $photos"
}

drop_incoming() {
  docker compose exec -T db sh -c 'PGOPTIONS="-c client_min_messages=warning" \
    dropdb -U "$POSTGRES_USER" --if-exists workflow_incoming' </dev/null
}

# Loads the backup beside the live database and only then swaps the two names, so a bad backup
# changes nothing and the old data is still there afterwards.
restore() {
  local source="${1:-latest}" answer web old found
  lock
  web="$(container web)"
  [ -n "$web" ] || die "WorkFlow isn't installed here yet. Start it first: docker compose up -d --wait"
  docker compose up -d --wait db

  if [ -f "$source" ]; then
    say "This puts back the database copy $source. Photos stay as they are."
  else
    need_off_site
    found="$(restic -- snapshots --compact "$source")" || die "couldn't read the off-site storage."
    grep -q '^[0-9a-f]\{8\} ' <<<"$found" ||
      die "there's no backup called $source. To list them: scripts/nightly-backup.sh status"
    say "This puts back the database and photos from this backup:"
    printf '%s\n' "$found"
  fi
  echo "The site will be off for about a minute. What's there now is kept under another name."
  read -rp "Type RESTORE to go ahead: " answer
  [ "$answer" = RESTORE ] || die "nothing was changed."

  say "Loading the backup beside the live database"
  drop_incoming
  docker compose exec -T db sh -c \
    'createdb -U "$POSTGRES_USER" -T template0 workflow_incoming' </dev/null
  if [ -f "$source" ]; then cat "$source"; else restic -- dump "$source" /backup/db.dump; fi |
    docker compose exec -T db sh -c \
      'exec pg_restore -U "$POSTGRES_USER" --no-owner --exit-on-error -d workflow_incoming' || {
    drop_incoming
    die "couldn't load that backup. The live data wasn't changed."
  }
  found="$(docker compose exec -T db sh -c \
    'psql -X -U "$POSTGRES_USER" -d workflow_incoming -Atc "select count(*) from organisations_organisation"' \
    </dev/null)"
  [ "$found" -gt 0 ] || die "that backup is empty. The live data wasn't changed."

  if [ ! -f "$source" ]; then
    say "Putting the photos back"
    restic --volumes-from "$web" -- restore "$source:/data/media" --quiet --target /data/media
  fi

  say "Switching over"
  old="before_restore_$(date +%Y%m%d_%H%M%S)"
  SITE_STOPPED=1
  docker compose stop web worker beat
  docker compose exec -T db sh -c '
    psql -X -q -v ON_ERROR_STOP=1 -v live="$POSTGRES_DB" -v old="$1" \
      -U "$POSTGRES_USER" -d postgres -o /dev/null' sh "$old" <<'SQL'
select pg_terminate_backend(pid) from pg_stat_activity where datname = :'live';
begin;
alter database :"live" rename to :"old";
alter database workflow_incoming rename to :"live";
commit;
SQL
  docker compose up -d --wait web # runs any newer migrations before the workers start
  docker compose up -d --wait worker beat
  SITE_STOPPED=""
  say "Restored. The data from before is in the database called $old (see docs/runbook-backup.md)."
  if [ -f "$CONFIG" ]; then schedule; fi
}

# --- setup ---

# ask VARIABLE "Question" 'pattern' "What to do if it doesn't match" [hidden]
ask() {
  local reply
  while true; do
    if [ "${5:-}" = hidden ]; then read -rsp "$2: " reply; else read -rp "$2: " reply; fi
    [ "${5:-}" != hidden ] || echo
    reply="$(printf '%s' "$reply" | tr -d '[:space:]')"
    [[ "$reply" =~ $3 ]] && break
    echo "    $4"
  done
  [ "${5:-}" != hidden ] || [ -z "$reply" ] || echo "    Got ${#reply} characters."
  printf -v "$1" '%s' "$reply"
}

# check_storage ENDPOINT BUCKET KEY_ID KEY REGION
# Asks the storage directly: restic retries for minutes, silently, when one of these is wrong.
check_storage() {
  local reason
  reason="$(printf 'user = "%s:%s"\n' "$3" "$4" |
    curl -s -m 30 -K - --aws-sigv4 "aws:amz:$5:s3" "$1/$2?list-type=2&max-keys=1" |
    sed -n 's/.*<Code>\([^<]*\)<.*/\1/p' | head -n 1)" || true
  case "$reason" in
    InvalidAccessKeyId) die "the storage doesn't know that keyID. Copy it again." ;;
    SignatureDoesNotMatch) die "that applicationKey doesn't belong to that keyID. Copy it again, or make a new key." ;;
    NoSuchBucket) die "there's no bucket called $2 at that endpoint." ;;
    AccessDenied) die "that key isn't allowed to use the bucket $2." ;;
  esac
}

# test_alert URL: makes the monitor raise an alert, to be sure that it reaches someone.
test_alert() {
  local arrived
  curl -fsS -m 15 -o /dev/null "$1/fail" || die "that ping URL doesn't work. Copy it again."
  say "Sent a test alert. Healthchecks should email you within a few minutes."
  ask arrived "Did it arrive? (yes/no)" '^(yes|no)$' "Type yes or no."
  [ "$arrived" = yes ] || echo "    Look in spam, then under Integrations on Healthchecks.io. Carrying on."
}

alerts() {
  need_off_site
  local ping
  ask ping "Healthchecks ping URL" '^https?://[A-Za-z0-9./:_-]+$' "It starts with https://"
  ping="${ping%/}"
  test_alert "$ping"
  NEW_CONFIG="$CONFIG.new"
  {
    grep -v '^BACKUP_PING_URL=' "$CONFIG"
    printf 'BACKUP_PING_URL=%s\n' "$ping"
  } >"$NEW_CONFIG"
  mv "$NEW_CONFIG" "$CONFIG"
  NEW_CONFIG=""
  ping_monitor ""
  say "Alerts are on. You'll be told if a backup fails or doesn't run."
}

setup() {
  local endpoint region bucket key_id key ping password again yes_no code=0 output saved=0
  docker compose exec -T db true </dev/null 2>/dev/null ||
    die "WorkFlow isn't running here. Start it first: docker compose up -d --wait"

  cat <<'TEXT'

Have these ready (docs/runbook-backup.md shows where to find them):
  - from Backblaze: the bucket's endpoint and name, and a key for that bucket
  - from Healthchecks.io: the ping URL of a check for this backup
  - somewhere safe to save a password that is NOT this server

TEXT
  ask endpoint "Bucket endpoint, like s3.eu-central-003.backblazeb2.com" \
    '^(https?://)?[A-Za-z0-9.-]+(:[0-9]+)?/?$' "Copy the Endpoint shown beside the bucket."
  endpoint="${endpoint%/}"
  [[ "$endpoint" == http* ]] || endpoint="https://$endpoint"
  region="$(sed -nE 's#^https?://s3\.([a-z0-9-]+)\..*#\1#p' <<<"$endpoint")"
  ask bucket "Bucket name" '^[A-Za-z0-9][A-Za-z0-9.-]{2,62}$' "Only letters, numbers and hyphens."
  ask key_id "keyID" '^[A-Za-z0-9]{8,}$' "That doesn't look like a keyID."
  ask key "applicationKey (hidden as you paste it)" '^[A-Za-z0-9+/=_-]{16,}$' \
    "That doesn't look like an applicationKey. Paste it again." hidden
  ask ping "Healthchecks ping URL, or Enter for no alerts" \
    '^(https?://[A-Za-z0-9./:_-]+)?$' "It starts with https://"
  ping="${ping%/}"
  ask password "Encryption password you saved earlier, or Enter to make a new one" \
    '^[A-Za-z0-9-]*$' "Only letters, numbers and hyphens." hidden
  if [ -z "$password" ]; then
    password="$(openssl rand -hex 16 | sed 's/..../&-/g; s/-$//')"
  else
    saved=1
  fi

  say "Checking the storage"
  curl -s -o /dev/null -m 20 "$endpoint" || die "couldn't reach $endpoint. Check the endpoint."
  check_storage "$endpoint" "$bucket" "$key_id" "$key" "${region:-us-east-1}"
  NEW_CONFIG="$CONFIG.new"
  cat >"$NEW_CONFIG" <<ENV
# Written by "scripts/nightly-backup.sh setup". Keep a copy of RESTIC_PASSWORD off this server.
RESTIC_REPOSITORY=s3:$endpoint/$bucket/workflow
RESTIC_PASSWORD=$password
AWS_ACCESS_KEY_ID=$key_id
AWS_SECRET_ACCESS_KEY=$key
AWS_DEFAULT_REGION=${region:-us-east-1}
BACKUP_PING_URL=$ping
ENV
  CONFIG="$NEW_CONFIG"

  output="$(LIMIT=60 restic -- cat config 2>&1)" || code=$?
  case "$code" in
    0) say "Found the backups already stored there" ;;
    10) # reachable, and nothing there yet
      if [ "$saved" -eq 0 ]; then
        printf '\nThis password opens your backups:\n\n    %s\n\n' "$password"
        echo "If the server is lost and you don't have it, nobody can open them: not you, not"
        echo "Backblaze. Save it now in two places that aren't this server."
        echo
        until [ "${again:-}" = "$password" ]; do
          ask again "Paste it back from where you saved it" '.' "Paste the password." hidden
          [ "$again" = "$password" ] || echo "    That's not the same. Try again."
        done
      fi
      restic -- init --quiet
      ;;
    12) die "this storage already holds backups with another password. Run setup again and enter that one." ;;
    *)
      printf '%s\n' "$output" | tail -n 3 >&2
      die "couldn't open the storage. Check the bucket name, keyID and applicationKey."
      ;;
  esac
  mv "$NEW_CONFIG" .env.backup
  NEW_CONFIG="" CONFIG=.env.backup

  if [ "$code" -eq 0 ] && restic -- snapshots --compact latest | grep -c "workflow" >/dev/null; then
    restic -- snapshots --compact --latest 3
    ask yes_no "Is this server the one with your current data? (yes/no)" '^(yes|no)$' "Type yes or no."
    if [ "$yes_no" = no ]; then
      say "Connected. Now bring your data back with: scripts/nightly-backup.sh restore"
      return 0
    fi
  fi

  if [ -n "$ping" ]; then
    test_alert "$ping"
  else
    say "No alerts: nobody will be told if a backup fails. Add them later with: scripts/nightly-backup.sh alerts"
  fi

  rm -f "$BACKUP_DIR/last-restore-test" # so that this first backup is also test-restored
  backup
  schedule
}

# --- timer ---

when_to_run() {
  local when
  when="$(setting .env BACKUP_SCHEDULE)"
  printf '%s\n' "${when:-*-*-* 02:00:00 Africa/Kampala}"
}

# timer_time UNIT PROPERTY: in the time zone the schedule is written in, not the server's.
timer_time() {
  TZ="$(when_to_run | sed -n 's|.* \([A-Za-z_]*/[A-Za-z_/]*\)$|\1|p')" systemctl show "$1" -P "$2"
}

schedule() {
  if [ "$(id -u)" -ne 0 ] || ! command -v systemctl >/dev/null; then
    say "The nightly timer was NOT turned on: it needs root and systemd."
    return 0
  fi
  cat >/etc/systemd/system/workflow-backup.service <<UNIT
[Unit]
Description=WorkFlow nightly backup
After=docker.service network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=$PWD/scripts/nightly-backup.sh backup
Environment=HOME=/root
Nice=10
IOSchedulingClass=idle
TimeoutStartSec=3h
UNIT
  cat >/etc/systemd/system/workflow-backup.timer <<UNIT
[Unit]
Description=WorkFlow nightly backup

[Timer]
OnCalendar=$(when_to_run)
RandomizedDelaySec=10min
Persistent=true

[Install]
WantedBy=timers.target
UNIT
  chmod 644 /etc/systemd/system/workflow-backup.{service,timer}
  systemctl daemon-reload
  systemctl enable --quiet --now workflow-backup.timer
  say "Nightly timer on. Next run: $(timer_time workflow-backup.timer NextElapseUSecRealtime)"
}

status() {
  if command -v systemctl >/dev/null && systemctl is-enabled --quiet workflow-backup.timer 2>/dev/null; then
    say "Next run: $(timer_time workflow-backup.timer NextElapseUSecRealtime)"
    say "Last nightly run: $(systemctl show workflow-backup.service -P Result) $(timer_time workflow-backup.service ExecMainExitTimestamp)"
  else
    say "The nightly timer is off"
  fi
  if [ -f "$CONFIG" ]; then
    say "Off-site:"
    restic -- snapshots --compact
    if [ -n "$(setting "$CONFIG" BACKUP_PING_URL)" ]; then
      say "Alerts: on"
    else
      say "Alerts: OFF, so nobody is told if a backup fails. Add them: scripts/nightly-backup.sh alerts"
    fi
    say "Last test restore: $(date -r "$BACKUP_DIR/last-restore-test" 2>/dev/null || echo never)"
  else
    say "Off-site: not set up"
  fi
  say "Database copies on this server:"
  ls -lh "$BACKUP_DIR/nightly"
}

case "${1:-}" in
  setup | alerts | backup | schedule | status) "$1" ;;
  test-restore) test_restore ;;
  restore) restore "${2:-latest}" ;;
  *)
    sed -n '3,12s/^# \{0,1\}//p' "$0"
    exit 2
    ;;
esac
