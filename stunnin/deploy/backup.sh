#!/usr/bin/env bash
# Nightly backup: database dump + uploaded files. Run from cron as the stunnin user:
#   15 2 * * * /srv/stunnin/app/deploy/backup.sh
# Copy /srv/stunnin/backups off the server (e.g. rclone to object storage) as well.
set -euo pipefail
STAMP=$(date +%Y%m%d-%H%M)
DEST=/srv/stunnin/backups
mkdir -p "$DEST"
set -a; . /srv/stunnin/app/.env; set +a
pg_dump --format=custom --file="$DEST/db-$STAMP.dump" "$DATABASE_URL"
tar -czf "$DEST/files-$STAMP.tar.gz" -C /srv/stunnin media protected
find "$DEST" -type f -mtime +14 -delete
