#!/usr/bin/env bash
# Build stage-1 as the graders do, start it with the spec's limits, and run these tests.
#   bash run_tests.sh [pytest args]            (inside WSL; Docker must work)
# Environment: STAGE_DIR (the folder to build, default the parent of this one), IMAGE_TAG (default df-tester-s1), PORT (default: a free one), CONTAINER (default
# df-tester-s1-svc). Uses its own container, so it does not touch the harness's.
set -u
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
stage="${STAGE_DIR:-$(cd "$here/.." && pwd)}"
tag="${IMAGE_TAG:-df-tester-s1}"
name="${CONTAINER:-df-tester-s1-svc}"
py="${PYTHON:-$HOME/df-venv/bin/python}"
port="${PORT:-$("$py" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')}"

docker rm -f "$name" >/dev/null 2>&1
docker build -t "$tag" "$stage" || exit 2
docker run -d --name "$name" --cpus 2 --memory 3g -e PORT=8080 -p "127.0.0.1:$port:8080" "$tag" >/dev/null || exit 2
trap 'docker rm -f "$name" >/dev/null 2>&1' EXIT

for _ in $(seq 1 120); do
  if curl -fsS "http://127.0.0.1:$port/health" >/dev/null 2>&1; then break; fi
  sleep 0.5
done
curl -fsS "http://127.0.0.1:$port/health" >/dev/null || { docker logs "$name" | tail -40; echo "no /health in 60 s"; exit 2; }

export EXPOSURE_URL="http://127.0.0.1:$port"
export EXPOSURE_RESTART_CMD="docker restart --signal KILL $name"
cd "$here" && "$py" -m pytest -p no:cacheprovider -q --maxfail=25 "$@"
