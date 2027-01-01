# HoopCut container image, built from https://github.com/drjackchan/HoopCut
# syntax is plain Dockerfile; no remote ADD.

FROM node:22-bookworm-slim AS ui
WORKDIR /src
COPY studio/package.json studio/package-lock.json ./studio/
RUN npm --prefix studio ci
COPY studio/ ./studio/
COPY assets/ ./assets/
RUN npm --prefix studio run build

FROM python:3.12-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOOPCUT_DATA_DIR=/data \
    YOLO_CONFIG_DIR=/data/ultralytics \
    YOLO_AUTOINSTALL=false \
    YOLO_OFFLINE=true

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg nginx libglib2.0-0 libgl1 curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN python -m pip install --no-cache-dir ./src/vendor/ultralytics ".[studio]"

COPY --from=ui /src/studio/dist /app/studio/dist
COPY nginx.conf /etc/hoopcut/nginx.conf
COPY entrypoint.sh /usr/local/bin/hoopcut-entrypoint
RUN chmod 755 /usr/local/bin/hoopcut-entrypoint \
    && mkdir -p /data \
    && useradd --create-home --uid 10001 hoopcut \
    && chown -R hoopcut:hoopcut /data /app

USER hoopcut
EXPOSE 8080
VOLUME ["/data"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8080/api/health | grep -q '"status":"healthy"' || exit 1
ENTRYPOINT ["/usr/local/bin/hoopcut-entrypoint"]
