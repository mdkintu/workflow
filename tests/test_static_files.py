"""ADR-22: with production settings the app serves its own static files, so a
host whose proxy only forwards requests still gets CSS and JS.
"""

import json
import os
import pathlib
import subprocess
import sys

from django.contrib.staticfiles import finders

from workflow.views import PRECACHE_STATIC

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent

# Runs in a subprocess because the settings module can't be swapped mid-run.
# No database is needed: WhiteNoise answers before the session middleware.
SCRIPT = """
import json, sys
import django
django.setup()
from django.conf import settings
from django.core.management import call_command
from django.test import Client
call_command("collectstatic", interactive=False, verbosity=0)
client = Client()
paths = json.loads(sys.argv[1])
print(json.dumps({
    "debug": settings.DEBUG,
    "status": {p: client.get(settings.STATIC_URL + p, secure=True).status_code for p in paths},
}))
"""


def test_prod_settings_serve_every_precached_static_file(tmp_path):
    """One missing file stops the service worker installing, so check them all.
    css/app.css is a build output and may be absent from a fresh checkout."""
    paths = [p for p in PRECACHE_STATIC if p != "css/app.css" or finders.find(p)]
    env = {
        "PATH": os.environ["PATH"],
        "ENV_FILE": str(tmp_path / "no.env"),
        "DJANGO_SETTINGS_MODULE": "workflow.settings.prod",
        "SECRET_KEY": "test-only",
        "SITE_HOST": "testserver",
        "SITE_URL": "https://testserver",
        "ALLOWED_HOSTS": "testserver",
        "DATABASE_URL": "postgres://unused:unused@unused/unused",
        "REDIS_URL": "redis://unused:6379/0",
        "SMS_BACKEND": "console",
        "STATIC_ROOT": str(tmp_path / "static"),
    }
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", SCRIPT, json.dumps(paths)],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout.strip().splitlines()[-1])
    assert output["debug"] is False
    assert output["status"] == dict.fromkeys(paths, 200)
