#!/usr/bin/env bash
# Local Home Assistant in Docker with the mailru_cloud_backup plugin installed.
#
# Usage: scripts/ha-docker.sh [start|stop|restart|logs|status|clean]
#   start   (default) copy the component into ha-config/ and create/start the container
#   stop    stop the container (keeps it for later)
#   restart re-copy the component and restart the container (picks up code changes)
#   logs    follow container logs (Ctrl-C to exit)
#   status  show container state and the HTTP readiness code
#   clean   stop and remove the container (ha-config/ is kept)
#
# Image: homeassistant/home-assistant:2026.11.0 by default; override with HA_IMAGE.
#   HA_IMAGE=homeassistant/home-assistant:stable scripts/ha-docker.sh start
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONTAINER="ha-mailru-test"
IMAGE="${HA_IMAGE:-homeassistant/home-assistant:2026.11.0}"
PORT="${HA_PORT:-8123}"
CONFIG_DIR="$REPO_ROOT/ha-config"

copy_component() {
  mkdir -p "$CONFIG_DIR/custom_components"
  rm -rf "$CONFIG_DIR/custom_components/mailru_cloud_backup"
  cp -r "$REPO_ROOT/custom_components/mailru_cloud_backup" \
    "$CONFIG_DIR/custom_components/"
  echo "component copied to $CONFIG_DIR/custom_components/mailru_cloud_backup"
}

container_exists() { docker ps -a --format '{{.Names}}' | grep -qx "$CONTAINER"; }
container_running() { docker ps --format '{{.Names}}' | grep -qx "$CONTAINER"; }

start() {
  copy_component
  if container_running; then
    echo "$CONTAINER already running on http://localhost:$PORT"
    return
  fi
  if container_exists; then
    docker start "$CONTAINER"
    echo "$CONTAINER started (existing) on http://localhost:$PORT"
    return
  fi
  docker run -d --name "$CONTAINER" \
    -p "$PORT:8123" \
    -v "$CONFIG_DIR:/config" \
    "$IMAGE"
  echo "$CONTAINER created from $IMAGE on http://localhost:$PORT"
}

stop() { docker stop "$CONTAINER"; }

restart() {
  copy_component
  if container_exists; then
    docker restart "$CONTAINER"
  else
    start
  fi
}

logs() { docker logs -f "$CONTAINER"; }

status() {
  docker ps -a --filter "name=$CONTAINER" --format '{{.Names}} {{.Status}}'
  printf 'HTTP %s\n' \
    "$(curl -s -o /dev/null -w '%{http_code}' "http://localhost:$PORT/" || true)"
}

clean() {
  if container_exists; then docker rm -f "$CONTAINER"; fi
  echo "$CONTAINER removed (ha-config/ kept)"
}

case "${1:-start}" in
  start) start ;;
  stop) stop ;;
  restart) restart ;;
  logs) logs ;;
  status) status ;;
  clean) clean ;;
  *) echo "unknown command: $1" >&2; exit 2 ;;
esac