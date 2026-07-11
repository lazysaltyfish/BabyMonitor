#!/usr/bin/env bash
set -uo pipefail

container="babymonitor-audio-cry-detect"

if ! command -v docker >/dev/null 2>&1; then
  echo "[ERROR] docker command is unavailable" >&2
  exit 1
fi

if ! docker inspect "$container" >/dev/null 2>&1; then
  echo "[ERROR] container $container does not exist" >&2
  exit 1
fi

state=$(docker inspect -f '{{.State.Status}}' "$container")
if [[ "$state" != "running" ]]; then
  echo "[ERROR] container $container is $state" >&2
  exit 1
fi

health=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$container")
if [[ -n "$health" && "$health" != "healthy" ]]; then
  echo "[ERROR] container $container health is $health" >&2
  exit 1
fi

if [[ -n "$health" ]]; then
  echo "[OK] container $container is running and $health"
else
  echo "[OK] container $container is running"
fi
