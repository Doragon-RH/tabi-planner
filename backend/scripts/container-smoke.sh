#!/bin/sh
set -eu

image=tabi-planner-backend:ci
name=tabi-backend-ci
port=19090
docker build -t "$image" .
docker run -d --name "$name" -p "127.0.0.1:$port:9090" \
  -e PORT=9090 -e APP_ENV=production -e K_SERVICE=ci-fixture \
  -e CORS_ORIGINS=https://preview.example.test \
  -e LOCAL_OPTIMIZATION_DB=/tmp/jobs.sqlite -e LOCAL_TEST_GRANTS_DB=/tmp/grants.sqlite \
  -e OLLAMA_BASE_URL=http://127.0.0.1:11434 -e OLLAMA_MODEL=fixture "$image"
trap 'docker logs "$name" || true; docker rm -f "$name" || true' EXIT
attempt=0
until curl --fail --silent --max-time 3 "http://127.0.0.1:$port/health"; do
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 30 ] || [ "$(docker inspect -f '{{.State.Running}}' "$name")" != "true" ]; then
    echo "Backend did not become ready" >&2
    exit 1
  fi
  sleep 1
done
test "$(docker exec "$name" id -u)" != 0
test "$(curl --silent -o /dev/null -w '%{http_code}' "http://127.0.0.1:$port/docs")" = 404
test "$(curl --silent -o /dev/null -w '%{http_code}' "http://127.0.0.1:$port/openapi.json")" = 404
curl --fail --silent -D - -o /dev/null \
  -H 'Origin: https://preview.example.test' "http://127.0.0.1:$port/health" |
  tr -d '\r' | grep -i '^access-control-allow-origin: https://preview.example.test$'
if curl --fail --silent -D - -o /dev/null \
  -H 'Origin: https://untrusted.example.test' "http://127.0.0.1:$port/health" |
  grep -iq '^access-control-allow-origin:'; then
  echo "Unexpected CORS permission" >&2
  exit 1
fi
test "$(curl --silent -o /dev/null -w '%{http_code}' \
  "http://127.0.0.1:$port/api/v1/trips/11111111-1111-4111-8111-111111111111/optimization-jobs")" = 404
test "$(curl --silent -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' \
  -d '{"interests":"fixture"}' "http://127.0.0.1:$port/api/v1/places/recommend")" = 503
docker exec "$name" sh -c 'test ! -e /tmp/jobs.sqlite && test ! -e /tmp/grants.sqlite'
echo "Container deployment smoke checks passed"
