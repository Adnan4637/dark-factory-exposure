#!/usr/bin/env bash
# Build stage-3 as the graders do, start it with the spec's limits, and run these tests.
#   bash run_tests.sh [pytest args]            (inside WSL; Docker must work)
# The import tests also need the two closed services as "previous" ones: stage-1 and stage-2 are built from
# ../../stage-1 and ../../stage-2 and started next to stage-3.
# Environment: STAGE_DIR (folder to build, default the parent of this one), PREVIOUS_DIR (stage-1 folder, default ../../stage-1; "none" skips),
# PREVIOUS2_DIR (stage-2 folder, default ../../stage-2; "none" skips), IMAGE_TAG (default df-tester-s3), PORT (default: a free one),
# CONTAINER (default df-tester-s3-svc). Uses its own containers, not the harness's. Give each concurrent run its own CONTAINER and IMAGE_TAG.
set -u
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
stage="${STAGE_DIR:-$(cd "$here/.." && pwd)}"
previous="${PREVIOUS_DIR:-$(cd "$here/../../stage-1" 2>/dev/null && pwd)}"
previous2="${PREVIOUS2_DIR:-$(cd "$here/../../stage-2" 2>/dev/null && pwd)}"
tag="${IMAGE_TAG:-df-tester-s3}"
name="${CONTAINER:-df-tester-s3-svc}"
prev_tag="${tag}-prev"
prev_name="${name}-prev"
prev2_tag="${tag}-prev2"
prev2_name="${name}-prev2"
py="${PYTHON:-$HOME/df-venv/bin/python}"
free_port() { "$py" -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'; }
port="${PORT:-$(free_port)}"

docker rm -f "$name" "$prev_name" "$prev2_name" >/dev/null 2>&1
docker build -t "$tag" "$stage" || exit 2
docker run -d --name "$name" --cpus 2 --memory 3g -e PORT=8080 -p "127.0.0.1:$port:8080" "$tag" >/dev/null || exit 2
trap 'docker rm -f "$name" "$prev_name" "$prev2_name" >/dev/null 2>&1' EXIT

wait_for() {
  for _ in $(seq 1 120); do
    if curl -fsS "http://127.0.0.1:$1/health" >/dev/null 2>&1; then return 0; fi
    sleep 0.5
  done
  return 1
}
wait_for "$port" || { docker logs "$name" | tail -40; echo "no /health in 60 s"; exit 2; }

export EXPOSURE_URL="http://127.0.0.1:$port"
export EXPOSURE_RESTART_CMD="docker restart --signal KILL $name"

if [ "$previous" != "none" ] && [ -n "$previous" ] && [ -d "$previous" ]; then
  prev_port="$(free_port)"
  docker build -t "$prev_tag" "$previous" || exit 2
  docker run -d --name "$prev_name" --cpus 2 --memory 3g -e PORT=8080 -p "127.0.0.1:$prev_port:8080" "$prev_tag" >/dev/null || exit 2
  wait_for "$prev_port" || { docker logs "$prev_name" | tail -40; echo "stage-1 service has no /health"; exit 2; }
  export EXPOSURE_PREVIOUS_URL="http://127.0.0.1:$prev_port"
fi

if [ "$previous2" != "none" ] && [ -n "$previous2" ] && [ -d "$previous2" ]; then
  prev2_port="$(free_port)"
  docker build -t "$prev2_tag" "$previous2" || exit 2
  docker run -d --name "$prev2_name" --cpus 2 --memory 3g -e PORT=8080 -p "127.0.0.1:$prev2_port:8080" "$prev2_tag" >/dev/null || exit 2
  wait_for "$prev2_port" || { docker logs "$prev2_name" | tail -40; echo "stage-2 service has no /health"; exit 2; }
  export EXPOSURE_PREVIOUS2_URL="http://127.0.0.1:$prev2_port"
fi

cd "$here" && "$py" -m pytest -p no:cacheprovider -q --maxfail=25 "$@"
