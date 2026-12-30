#!/bin/sh
# Runs create_owner.py inside the web container, from any folder.
cd "$(dirname "$0")/.." || exit 1
exec docker compose exec web python manage.py shell -v 0 -c "$(cat deploy/create_owner.py)"
