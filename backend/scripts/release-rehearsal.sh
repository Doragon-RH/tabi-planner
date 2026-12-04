#!/bin/sh
set -eu

# Disposable, local-only rehearsal. No registry push, cloud CLI or real credentials.
if [ "$#" -ne 2 ]; then
  echo "Usage: $0 baseline-backend-directory candidate-backend-directory" >&2
  exit 2
fi
baseline_dir=$1
candidate_dir=$2
baseline_name="tabi-release-baseline-$$"
candidate_name="tabi-release-candidate-$$"
production_name="tabi-release-production-$$"
production_origin=https://production.example.test
preview_origin=https://preview.example.test

cleanup() {
  for container in "$baseline_name" "$candidate_name" "$production_name"; do
    docker rm -f "$container" >/dev/null 2>&1 || true
  done
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Distinguish revisions even when this workflow itself is the only changed file.
baseline=$(docker build --quiet --label "tabi.rehearsal=baseline-$$" "$baseline_dir")
candidate=$(docker build --quiet --label "tabi.rehearsal=candidate-$$" "$candidate_dir")
test "$baseline" != "$candidate"
echo "Baseline local image: $baseline"
echo "Candidate local image: $candidate"

start() {
  docker run -d --name "$1" -p "127.0.0.1:$2:9090" \
    -e PORT=9090 -e K_SERVICE=release-rehearsal -e "APP_ENV=$3" -e "CORS_ORIGINS=$4" \
    -e LOCAL_OPTIMIZATION_DB=/tmp/jobs.sqlite -e LOCAL_TEST_GRANTS_DB=/tmp/grants.sqlite \
    -e OLLAMA_BASE_URL=http://127.0.0.1:11434 -e OLLAMA_MODEL=fixture "$5" >/dev/null
}

status() {
  curl --silent --show-error --max-time 5 -o /dev/null -w '%{http_code}' "$@"
}

verify() {
  name=$1
  port=$2
  allowed=$3
  rejected=$4
  expected_image=$5
  url="http://127.0.0.1:$port"
  attempt=0
  until curl --fail --silent --max-time 3 "$url/health" >/dev/null; do
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 30 ] || [ "$(docker inspect -f '{{.State.Running}}' "$name")" != true ]; then
      docker logs "$name" >&2
      return 1
    fi
    sleep 1
  done
  test "$(docker inspect -f '{{.Image}}' "$name")" = "$expected_image"
  test "$(docker exec "$name" id -u)" != 0
  curl --fail --silent --max-time 5 "$url/health" |
    python3 -c 'import json,sys; d=json.load(sys.stdin); assert d["status"]=="ok" and d["service"]=="tabi-planner-backend"'
  test "$(status "$url/docs")" = 404
  test "$(status "$url/openapi.json")" = 404
  test "$(status "$url/api/v1/account/me")" = 401
  test "$(status "$url/api/v1/trips/11111111-1111-4111-8111-111111111111/optimization-jobs")" = 404
  test "$(status -H 'Content-Type: application/json' \
    -d '{"interests":"fixture"}' "$url/api/v1/places/recommend")" = 503
  docker exec "$name" sh -c 'test ! -e /tmp/jobs.sqlite && test ! -e /tmp/grants.sqlite'
  headers=$(curl --fail --silent --show-error --max-time 5 -D - -o /dev/null \
    -X OPTIONS -H "Origin: $allowed" -H 'Access-Control-Request-Method: GET' \
    -H 'Access-Control-Request-Headers: authorization' "$url/api/v1/account/me" | tr -d '\r')
  printf '%s\n' "$headers" | grep -iFx "access-control-allow-origin: $allowed"
  denied=$(curl --silent --show-error --max-time 5 -D - -o /dev/null \
    -X OPTIONS -H "Origin: $rejected" -H 'Access-Control-Request-Method: GET' \
    -H 'Access-Control-Request-Headers: authorization' "$url/api/v1/account/me" | tr -d '\r')
  if printf '%s\n' "$denied" | grep -iq '^access-control-allow-origin:'; then
    echo "Unexpected cross-environment CORS permission" >&2
    return 1
  fi
}

# Keep the previous production image running while validating the candidate in preview.
start "$baseline_name" 19090 production "$production_origin" "$baseline"
verify "$baseline_name" 19090 "$production_origin" "$preview_origin" "$baseline"
start "$candidate_name" 19091 preview "$preview_origin" "$candidate"
verify "$candidate_name" 19091 "$preview_origin" "$production_origin" "$candidate"
verify "$baseline_name" 19090 "$production_origin" "$preview_origin" "$baseline"

# Promote the same immutable candidate image (no rebuild), then switch back to baseline.
docker rm -f "$baseline_name" >/dev/null
start "$production_name" 19090 production "$production_origin" "$candidate"
verify "$production_name" 19090 "$production_origin" "$preview_origin" "$candidate"
docker rm -f "$production_name" >/dev/null
start "$baseline_name" 19090 production "$production_origin" "$baseline"
verify "$baseline_name" 19090 "$production_origin" "$preview_origin" "$baseline"

# Reject a local environment when simulating Cloud Run startup.
set +e
timeout 20s docker run --rm --name "tabi-release-invalid-$$" \
  -e K_SERVICE=release-rehearsal -e APP_ENV=local "$candidate" >/dev/null 2>&1
invalid_status=$?
set -e
docker rm -f "tabi-release-invalid-$$" >/dev/null 2>&1 || true
test "$invalid_status" = 1
echo "Local immutable-image promotion, rollback and environment-isolation rehearsal passed"
