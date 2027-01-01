#!/bin/sh
set -eu

mkdir -p /data/ultralytics/Ultralytics
SETTINGS=/data/ultralytics/Ultralytics/settings.json
if [ ! -f "$SETTINGS" ]; then
  cat > "$SETTINGS" << 'JSON'
{
  "settings_version": "0.0.8",
  "datasets_dir": "/data/datasets",
  "weights_dir": "/data/weights",
  "runs_dir": "/data/runs",
  "uuid": "0000000000000000000000000000000000000000000000000000000000000000",
  "sync": false,
  "api_key": "",
  "openai_api_key": "",
  "clearml": true,
  "comet": true,
  "dvc": true,
  "mlflow": true,
  "raytune": true,
  "tensorboard": false,
  "wandb": false,
  "vscode_msg": true,
  "openvino_msg": true
}
JSON
fi

hoopcut studio --port 5001 --data-dir /data &
studio_pid=$!

nginx -c /etc/hoopcut/nginx.conf -g 'daemon off;' &
nginx_pid=$!

term() {
  kill "$studio_pid" "$nginx_pid" 2>/dev/null || true
}
trap term INT TERM

while kill -0 "$studio_pid" 2>/dev/null && kill -0 "$nginx_pid" 2>/dev/null; do
  sleep 2
done

term
wait || true
exit 1
