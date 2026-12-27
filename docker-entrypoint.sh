#!/bin/sh
# Starts Requestarr in the Docker image.
#
# The container starts as root only to give the data folder to PUID:PGID
# (1000:1000 unless set). Older images ran as root, so an existing data
# folder belongs to root until this hands it over, once. Requestarr itself
# then switches to PUID:PGID before it opens anything (requestarr/runas.py).
set -eu

if [ "$(id -u)" != "0" ]; then
  # Started with `user:` (or --user) already: nothing to hand over.
  exec "$@"
fi

PUID="${PUID:-1000}"
PGID="${PGID:-1000}"
case "$PUID:$PGID" in
  *[!0-9:]* | :* | *: )
    echo "PUID and PGID must be numbers (a user and a group id)." >&2
    exit 1
    ;;
esac
if [ "$PUID" -eq 0 ] || [ "$PGID" -eq 0 ]; then
  echo "PUID and PGID can't be 0: Requestarr doesn't run as root. Use your own user's ids." >&2
  exit 1
fi
export PUID PGID

data="${REQUESTARR_DATA_DIR:-/data}"
mkdir -p "$data"
if [ -n "$(find "$data" \( ! -user "$PUID" -o ! -group "$PGID" \) -print -quit)" ]; then
  echo "Giving $data to $PUID:$PGID (first start as an ordinary user, or PUID/PGID changed)."
  chown -R "$PUID:$PGID" "$data"
fi

exec "$@"
