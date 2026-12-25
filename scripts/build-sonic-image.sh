#!/usr/bin/env bash
# Build the SONiC-VM image for netlab from a community sonic-vs.img.gz, with srl-labs/vrnetlab,
# and push it to the kind registry as kind-registry:5000/sonic-vm:<version> (and :latest).
#
#   bash scripts/build-sonic-image.sh ~/images/sonic-vs.img.gz 202505
#
# Get sonic-vs.img.gz from the SONiC Azure pipeline (a release branch such as 202505, platform
# "vs"); see https://containerlab.dev/manual/kinds/sonic-vm/. Needs docker, git, make, gzip.
set -euo pipefail
IMG="${1:?usage: build-sonic-image.sh <sonic-vs.img.gz> <version, e.g. 202505>}"
VER="${2:?usage: build-sonic-image.sh <sonic-vs.img.gz> <version, e.g. 202505>}"
REG_PORT="${REG_PORT:-5001}"
[ "$(id -u)" -ne 0 ] || { echo "Run as your normal user, not with sudo." >&2; exit 1; }
[ -f "$IMG" ] || { echo "No such file: $IMG" >&2; exit 1; }
for t in docker git make gzip; do command -v "$t" >/dev/null || { echo "Missing: $t" >&2; exit 1; }; done

WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
git clone --depth 1 https://github.com/srl-labs/vrnetlab.git "$WORK/vrnetlab"
echo "== unpacking $IMG"
gzip -dc "$IMG" > "$WORK/vrnetlab/sonic/sonic-vs-${VER}.qcow2"
echo "== building with vrnetlab (make)"
make -C "$WORK/vrnetlab/sonic"
built="$(docker images --format '{{.Repository}}:{{.Tag}}' | grep -i sonic | grep -- "${VER}" | head -1)"
[ -n "$built" ] || { echo "vrnetlab finished but no SONiC image tagged ${VER} was found" >&2; exit 1; }
echo "== built $built"
for tag in "$VER" latest; do
  docker tag "$built" "kind-registry:5000/sonic-vm:${tag}"
  if curl -fs "http://localhost:${REG_PORT}/v2/" >/dev/null; then
    docker tag "$built" "localhost:${REG_PORT}/sonic-vm:${tag}"
    docker push "localhost:${REG_PORT}/sonic-vm:${tag}"
  fi
done
echo "Done: kind-registry:5000/sonic-vm:${VER} (and :latest), the default image of SONiC nodes."
