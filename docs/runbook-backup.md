# Runbook: backups

Everything here is run on the server, as root, from the project folder (`/home/workflow` on the
VPS). Why it works this way: ADR-25.

## What is kept

| What | Where | For how long |
|---|---|---|
| Database and photos, encrypted | Off-site storage (Backblaze B2) | 7 daily, 4 weekly and 6 monthly backups |
| Database only | On the server, in `BACKUP_DIR/nightly/` | 7 days |

It runs every night at 02:00 Kampala time. If the server was off at 02:00, it runs when the server
comes back. Once a month it also restores the newest backup into a throwaway database and checks
that the data and every photo are there.

**Not included:** the code (it's on GitHub) and `.env` (make a new one on a new server).

## Turn it on

**1. Backblaze** (backblaze.com, B2 Cloud Storage; the first 10 GB is free)
1. Create an account. If it offers a choice of region, pick the one nearest the server.
2. **Buckets → Create a Bucket.** Choose **Private**. Copy the bucket's **name** and **Endpoint**.
3. **Lifecycle Settings** on that bucket: **Keep only the last version of the file.** Otherwise
   deleted backups keep taking up space.
4. **Application Keys → Add a New Application Key.** Allow access to **that bucket only**, with
   **Read and Write**. Copy the **keyID** and **applicationKey**; the second is shown only once.

**2. Healthchecks.io** (free for 20 checks). This is what tells you when a backup fails, or when
the server is down and can't tell you itself.
1. Create an account and add a check. Set **Period** to 1 day and **Grace** to 6 hours.
2. Copy its **ping URL**.

Skipped this during setup? Add it any time with `scripts/nightly-backup.sh alerts`.

**3. On the server**
```bash
scripts/nightly-backup.sh setup
```
It asks for the details above, checks them, and makes the password that opens your backups. **Save
that password in two places that aren't the server.** Without it the backups can't be opened by
anyone. It then sends a test alert, makes the first backup, proves that it restores, and turns on
the nightly timer.

## Check it

```bash
scripts/nightly-backup.sh status          # next run, last result, and every backup
scripts/nightly-backup.sh test-restore    # prove the newest one restores; live data isn't touched
journalctl -u workflow-backup -n 50       # what the last run said
```

**If an alert arrives,** the last command shows why. Fix that, then run
`scripts/nightly-backup.sh backup`. When it finishes, Healthchecks goes back to green.

## Put data back

Anything recorded after the backup won't be in the restored data. Changes still waiting on phones
are sent again by themselves.

### Someone deleted something by mistake
```bash
scripts/nightly-backup.sh status                 # find the ID of a backup from before it happened
scripts/nightly-backup.sh restore THE_ID         # database and photos
```
To use one of the server's own copies instead, give its full path:
`scripts/nightly-backup.sh restore /var/backups/workflow/nightly/db-....dump`

The backup is loaded beside the live data and then swapped in, so a bad backup changes nothing.
What was live is kept as a database called `before_restore_<date>`.

### The server is lost
1. Install Docker on a new server and point the domain at it.
2. Get the code from GitHub, and make a new `.env` from `deploy/vps.env.example` with new secrets.
   Everyone has to log in again, but their PINs still work.
3. Start it empty: `docker compose build web && docker compose up -d --wait`
4. `scripts/nightly-backup.sh setup`, with the same bucket and **the password you saved**. Answer
   **no** when it asks if this server has your current data.
5. `scripts/nightly-backup.sh restore`

### Undo a restore
```bash
docker compose exec db psql -U workflow -lqt | grep before_restore    # find its name
docker compose stop web worker beat
docker compose exec db psql -U workflow -d postgres \
  -c 'alter database workflow rename to unwanted' \
  -c 'alter database before_restore_DATE rename to workflow'
docker compose up -d --wait
```
Once you're sure which one you want, delete the other:
`docker compose exec db dropdb -U workflow unwanted`

## Passwords and keys

- **Lost the backup password, but the server still works:** it's in `.env.backup` on the server.
  Copy it somewhere safe now.
- **New Backblaze key:** run `setup` again with the same bucket and the same password.
- **The server was broken into:** its key can also delete the off-site backups. Delete that key in
  Backblaze first, then make a new one.
