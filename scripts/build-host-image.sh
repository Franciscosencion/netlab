#!/usr/bin/env bash
# Build the netlab-host image and make it available to both runtimes:
#   - tagged kind-registry:5000/netlab-host:<tag> in local Docker (containerlab with Docker)
#   - pushed to the kind registry on localhost:<port> (Clabernetes)
# Safe to re-run.
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
TAG="${HOST_TAG:-1.0}"
REG_PORT="${REG_PORT:-5001}"
NAME="kind-registry:5000/netlab-host:${TAG}"
docker build -t "$NAME" "$DIR/images/netlab-host"
if curl -fs "http://localhost:${REG_PORT}/v2/" >/dev/null; then
  docker tag "$NAME" "localhost:${REG_PORT}/netlab-host:${TAG}"
  docker push "localhost:${REG_PORT}/netlab-host:${TAG}"
else
  echo "kind registry not on localhost:${REG_PORT}; built for Docker only (run scripts/c9s-cluster.sh for Clabernetes)"
fi
