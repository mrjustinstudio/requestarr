# --- web UI build ---
# No --platform=$BUILDPLATFORM here: Synology's Container Manager builds
# without BuildKit and doesn't know that variable.
FROM node:26-alpine AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
# Exactly the versions in package-lock.json, so every build is the same.
RUN npm ci
COPY frontend/ ./
RUN npm run build

# --- server ---
FROM python:3.15-slim AS runtime
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY backend/pyproject.toml ./
COPY backend/requestarr ./requestarr
COPY --from=frontend /app/backend/requestarr/static ./requestarr/static
# pip is only needed to install Requestarr. It carries its own old copies of
# other packages, which image checks report, so it leaves the image
# afterwards, with the copy Python keeps for ensurepip. Nothing at run time
# uses either; the last line fails the build if pip is still there.
RUN pip install . \
 && python -m pip uninstall --yes pip \
 && rm -rf /usr/local/lib/python3*/ensurepip/_bundled \
 && ! python -c "import pip" 2>/dev/null
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
# A copy made on Windows can arrive with CRLF line endings, and then the
# script won't start ("no such file or directory"). Strip them here.
RUN sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh \
 && chmod 0755 /usr/local/bin/docker-entrypoint.sh

# Requestarr runs as PUID:PGID, never as root. The entrypoint starts as root
# only to give the data folder to that user (see docker-entrypoint.sh).
ENV REQUESTARR_DATA_DIR=/data PUID=1000 PGID=1000
VOLUME ["/data"]
EXPOSE 7979

# Asks the health route at REQUESTARR_PORT and under REQUESTARR_URL_BASE.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-m", "requestarr.healthcheck"]

# Reviewed: the image starts as root only so the entrypoint can give /data to
# PUID:PGID once; Requestarr then switches to that user before it opens
# anything (backend/requestarr/runas.py), the way the *arr images do.
# PUID or PGID 0 is refused.
# nosemgrep: dockerfile.security.missing-user-entrypoint.missing-user-entrypoint
ENTRYPOINT ["docker-entrypoint.sh"]
# nosemgrep: dockerfile.security.missing-user.missing-user
CMD ["requestarr"]
