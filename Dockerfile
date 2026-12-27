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
RUN pip install .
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

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; \
sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:7979/api/system/health', timeout=4).status == 200 else 1)"

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["requestarr"]
