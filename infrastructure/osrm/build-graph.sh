#!/bin/sh
set -eu
# Run in an isolated directory with a reviewed .osm.pbf or .osm file.
if [ "$#" -ne 2 ]; then
  echo "Usage: $0 data-directory input.osm.pbf" >&2
  exit 2
fi
dir=$(cd "$1" && pwd)
input=$2
case "$input" in
  */*|.*|-*) echo "Use a simple filename in the data directory" >&2; exit 2;;
  *.osm.pbf) stem=${input%.osm.pbf};;
  *.osm) stem=${input%.osm};;
  *) echo "Expected .osm.pbf or .osm input" >&2; exit 2;;
esac
test -f "$dir/$input"
# Prevent silently reusing or overwriting an older graph.
if find "$dir" -maxdepth 1 -name "$stem.osrm*" | grep -q .; then
  echo "Graph already exists; use a clean versioned directory" >&2
  exit 2
fi
image=ghcr.io/project-osrm/osrm-backend:v26.9.0-debian
docker run --rm --mount "type=bind,source=$dir,target=/data" "$image" osrm-extract -p /opt/car.lua "/data/$input"
docker run --rm --mount "type=bind,source=$dir,target=/data" "$image" osrm-partition "/data/$stem.osrm"
docker run --rm --mount "type=bind,source=$dir,target=/data" "$image" osrm-customize "/data/$stem.osrm"
