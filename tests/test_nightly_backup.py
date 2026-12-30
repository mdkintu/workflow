"""scripts/nightly-backup.sh (ADR-25): what it does when something goes wrong.
Docker and curl are stand-ins that record how they were called; the real
round trip (back up, lose the data, restore) is in docs/runbook-backup.md."""

import os
import pathlib
import shutil
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "nightly-backup.sh"
pytestmark = pytest.mark.skipif(
    not SCRIPT.exists() or shutil.which("flock") is None,
    reason="scripts/ isn't in the test image",
)

FAKE_DOCKER = """#!/bin/bash
echo "docker $*" >> "$CALLS"
case "$*" in
  *"count(*) from organisations_organisation"*) echo "${BUSINESSES:-1}" ;;
  *pg_dump*) echo PGDMP; [ "${FAIL:-}" != dump ] ;;
  "compose ps -aq"*) echo container-id ;;
  *" backup --quiet "*) [ "${FAIL:-}" != upload ] ;;
esac
"""
FAKE_CURL = """#!/bin/bash
echo "ping ${*: -1}" >> "$CALLS"
"""
SECRETS = ("encryption-password", "storage-secret")
CONFIG = f"""RESTIC_REPOSITORY=s3:https://storage.example/bucket/workflow
RESTIC_PASSWORD={SECRETS[0]}
AWS_ACCESS_KEY_ID=keyid
AWS_SECRET_ACCESS_KEY={SECRETS[1]}
BACKUP_PING_URL=https://ping.example/abc
"""


@pytest.fixture
def server(tmp_path):
    """A project folder with off-site storage set up. Call it to run a backup:
    returns (exit code, output, calls made)."""
    (tmp_path / "scripts").mkdir()
    shutil.copy(SCRIPT, tmp_path / "scripts")
    (tmp_path / ".env").write_text("BACKUP_DIR=./kept\n")
    (tmp_path / ".env.backup").write_text(CONFIG)
    (tmp_path / "kept").mkdir()
    (tmp_path / "kept" / "last-restore-test").touch()  # so no monthly test is due
    for name, body in (("docker", FAKE_DOCKER), ("curl", FAKE_CURL)):
        fake = tmp_path / "bin" / name
        fake.parent.mkdir(exist_ok=True)
        fake.write_text(body)
        fake.chmod(0o755)
    calls = tmp_path / "calls.log"

    def run(**env):
        calls.write_text("")
        result = subprocess.run(  # noqa: S603
            ["bash", str(tmp_path / "scripts" / SCRIPT.name), "backup"],  # noqa: S607
            env={"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "CALLS": str(calls), **env},
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return result.returncode, result.stdout + result.stderr, calls.read_text()

    run.folder = tmp_path
    run.copies = lambda: sorted(p.name for p in (tmp_path / "kept" / "nightly").iterdir())
    return run


def _pings(calls):
    return [line.split("/abc")[1] for line in calls.splitlines() if line.startswith("ping ")]


def test_a_backup_goes_off_site_and_old_ones_are_thinned_out(server):
    code, output, calls = server()

    assert code == 0, output
    assert "backup --quiet /backup /data/media" in calls
    assert "--keep-daily 7 --keep-weekly 4 --keep-monthly 6 --prune" in calls
    # Without a fixed name every night counts as a new computer and nothing is thinned out.
    assert all("--hostname workflow" in c for c in calls.splitlines() if "restic/restic" in c)
    assert len(server.copies()) == 1
    assert _pings(calls) == ["/start", ""]


@pytest.mark.parametrize(
    ("env", "reaches_storage"),
    [({"BUSINESSES": "0"}, False), ({"FAIL": "dump"}, False), ({"FAIL": "upload"}, True)],
    ids=["empty-database", "copy-fails", "upload-fails"],
)
def test_every_failure_raises_the_alert(server, env, reaches_storage):
    code, _output, calls = server(**env)

    assert code != 0
    assert _pings(calls) == ["/start", "/fail"]
    assert ("backup --quiet" in calls) is reaches_storage
    assert " forget " not in calls  # never thin out good backups after a bad night


def test_a_failed_copy_leaves_no_file_that_looks_like_a_backup(server):
    server(FAIL="dump")
    assert server.copies() == []


def test_without_off_site_storage_the_server_still_keeps_a_copy(server):
    (server.folder / ".env.backup").unlink()
    code, output, calls = server()

    assert code == 0
    assert "only on this server" in output
    assert len(server.copies()) == 1
    assert "restic" not in calls
    assert _pings(calls) == []


def test_secrets_never_appear_on_a_command_line_or_in_the_output(server):
    _code, output, calls = server()
    for secret in SECRETS:
        assert secret not in calls
        assert secret not in output
