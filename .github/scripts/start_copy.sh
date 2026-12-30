#!/usr/bin/env bash
# Start a throwaway copy of Requestarr for the quality checks that need one
# running (.github/workflows/quality.yml), from the image the image job built.
#
#   .github/scripts/start_copy.sh [--no-people]
#
# 1. Loads the image (requestarr-image.tar.gz in the working folder).
# 2. Shuts the copy in: anything it starts toward the internet is refused, so
#    nothing a check makes it do reaches TMDB, Radarr, Plex or anyone else. It
#    can still answer this runner. A test connection proves the wall is up.
# 3. Starts it on http://127.0.0.1:7979 with the daily timers off and an empty
#    data folder, as this runner's user (PUID/PGID), and waits for it. The
#    runner reaches it through Docker's network, which never counts as the
#    home network for the first admin, so remote setup is allowed: no one
#    else can reach this copy.
# 4. Writes the full API description, every route marked by who may use it
#    (full_openapi.py), to $RUNNER_TEMP/full-openapi.json.
# 5. Unless --no-people: makes ci-admin, ci-member and the ci-app key
#    (ci_people.py). With --no-people the first admin is made by a check, on
#    the first-run page.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
url="http://127.0.0.1:7979"
tmp="${RUNNER_TEMP:-/tmp}"
data="$tmp/requestarr-data"

docker load --input requestarr-image.tar.gz
mkdir -p "$data"

subnet="$(docker network inspect bridge --format '{{(index .IPAM.Config 0).Subnet}}')"
sudo iptables -I DOCKER-USER -s "$subnet" ! -d "$subnet" -m conntrack --ctstate NEW -j REJECT
echo "The copy's network ($subnet) can't start connections outside itself"

# on-failure, as Requestarr expects in Docker: Restart (from the account
# menu, which ZAP's crawler can click) ends the process with code 3 for the
# restart policy to start it again.
docker run --detach --name requestarr --restart on-failure \
  --publish 127.0.0.1:7979:7979 \
  --env PUID="$(id -u)" --env PGID="$(id -g)" \
  --env REQUESTARR_TIMERS_ON=false \
  --env REQUESTARR_ALLOW_REMOTE_SETUP=true \
  --volume "$data:/data" \
  --volume "$here:/ci:ro" \
  requestarr-ci:test

for _ in $(seq 1 90); do
  if curl --silent --fail "$url/api/system/health" > /dev/null; then break; fi
  sleep 1
done
if ! curl --silent --fail "$url/api/system/health"; then
  docker logs requestarr
  exit 1
fi
echo

if docker exec requestarr python -c "import socket; socket.create_connection(('1.1.1.1', 443), timeout=5)" 2> /dev/null; then
  echo "The copy reached the internet: the wall isn't up" >&2
  exit 1
fi
echo "Checked: the copy can't reach the internet"

# Its own empty data folder, so the description never touches the copy's.
docker exec --user "$(id -u):$(id -g)" --env REQUESTARR_DATA_DIR=/tmp/spec requestarr \
  python /ci/full_openapi.py > "$tmp/full-openapi.json"
echo "FULL_OPENAPI=$tmp/full-openapi.json" >> "${GITHUB_ENV:-/dev/null}"

echo "REQUESTARR_URL=$url" >> "${GITHUB_ENV:-/dev/null}"
if [ "${1:-}" != "--no-people" ]; then
  REQUESTARR_URL="$url" python3 "$here/ci_people.py"
fi
