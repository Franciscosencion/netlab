#!/usr/bin/env bash
# Rebuilds the local Clabernetes environment on WSL2:
#   kind cluster (with containerd reading /etc/containerd/certs.d)
#   + local registry "kind-registry" on the kind network
#   + cEOS pushed to that registry
#   + Clabernetes installed via Helm, trusting the registry over plain HTTP.
# Safe to re-run: existing cluster/registry are reused.
set -euo pipefail

CLUSTER="${CLUSTER:-c9s}"
REG_NAME="kind-registry"
REG_PORT="5001"                       # host-side port (localhost:5001)
CEOS_IMAGE="${CEOS_IMAGE:-ceos:4.36.3.2M}"
DIR="$HOME/labs/c9s"

# ---- preflight: say what is missing before changing anything
if [ "$(id -u)" -eq 0 ]; then
  echo "Run this as your normal user, not with sudo: it keeps its files in your home folder and" >&2
  echo "calls sudo itself where it needs to.   bash scripts/c9s-cluster.sh" >&2
  exit 1
fi
missing=()
for t in docker kind kubectl helm; do command -v "$t" >/dev/null || missing+=("$t"); done
if [ ${#missing[@]} -gt 0 ]; then
  echo "Missing: ${missing[*]}. Install the tools first:   bash scripts/install-tools.sh" >&2
  echo "(then close and reopen the terminal, and run this script again; docs/INSTALL.md steps 2 and 5)" >&2
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "Docker is not reachable as $USER. If install-tools.sh just added you to the docker group," >&2
  echo "close and reopen the terminal (or run 'wsl --shutdown' in PowerShell) and try again." >&2
  exit 1
fi
if ! docker image inspect "$CEOS_IMAGE" >/dev/null 2>&1; then
  echo "cEOS image $CEOS_IMAGE is not in Docker. Import it first (docs/INSTALL.md step 3), or name" >&2
  echo "the one you have:   CEOS_IMAGE=ceos:<version> bash scripts/c9s-cluster.sh" >&2
  exit 1
fi

mkdir -p "$DIR/certs.d/${REG_NAME}:5000"

# containerd on the node: pull kind-registry:5000 over HTTP
cat > "$DIR/certs.d/${REG_NAME}:5000/hosts.toml" <<EOF
[host."http://${REG_NAME}:5000"]
  capabilities = ["pull", "resolve"]
EOF

# kind cluster config: enable certs.d and mount it into the node
cat > "$DIR/kind-c9s.yaml" <<EOF
kind: Cluster
apiVersion: kind.x-k8s.io/v1alpha4
containerdConfigPatches:
- |-
  [plugins."io.containerd.grpc.v1.cri".registry]
    config_path = "/etc/containerd/certs.d"
nodes:
- role: control-plane
  extraMounts:
  - hostPath: $DIR/certs.d
    containerPath: /etc/containerd/certs.d
EOF

# Clabernetes values: let the controller read manifests from the HTTP registry
cat > "$DIR/c9s-values.yaml" <<EOF
globalConfig:
  imagePull:
    registryMetadataTrust:
      - registry: ${REG_NAME}:5000
        plainHTTP: true
EOF

# File-watch limits that kind needs (lost on WSL restart unless persisted)
sudo sysctl -q -w fs.inotify.max_user_watches=524288 fs.inotify.max_user_instances=512

if kind get clusters 2>/dev/null | grep -qx "$CLUSTER"; then
  echo "Cluster '$CLUSTER' already exists, reusing it"
else
  kind create cluster --name "$CLUSTER" --config "$DIR/kind-c9s.yaml"
fi

if ! docker inspect "$REG_NAME" >/dev/null 2>&1; then
  docker run -d --restart=always -p "127.0.0.1:${REG_PORT}:5000" --name "$REG_NAME" registry:2
fi
docker network connect kind "$REG_NAME" 2>/dev/null || true

# Push cEOS (must already be imported into local Docker)
REPO_TAG="${CEOS_IMAGE#*/}"           # strip any registry prefix
docker tag "$CEOS_IMAGE" "localhost:${REG_PORT}/${REPO_TAG}"
docker push "localhost:${REG_PORT}/${REPO_TAG}"

# Lab hosts: the small netlab-host image (iperf, tcpdump, iproute2, SSH)
REG_PORT="$REG_PORT" "$(cd "$(dirname "$0")" && pwd)/build-host-image.sh"

helm upgrade --install --create-namespace --namespace c9s clabernetes \
  oci://ghcr.io/clabernetes/clabernetes/clabernetes -f "$DIR/c9s-values.yaml"
kubectl -n c9s rollout status deploy/clabernetes-manager --timeout=180s || kubectl -n c9s get pods

# Lab-sized resource requests. Clabernetes reserves 1 CPU and 2 GiB per cEOS by default, so a
# single-node cluster with 16 CPUs schedules at most ~15 cEOS and leaves the rest Pending. A
# request is only a reservation, not a cap: cEOS still uses more CPU while it boots.
CEOS_CPU="${CEOS_CPU:-250m}" CEOS_MEM="${CEOS_MEM:-1Gi}"
# SONiC-VM runs a 4 GB VM inside its pod (vrnetlab), so reserve the memory it will use.
SONIC_CPU="${SONIC_CPU:-500m}" SONIC_MEM="${SONIC_MEM:-4Gi}"
for i in $(seq 1 30); do
  read -r CFG_NS CFG_NAME < <(kubectl get configs.c9s.run -A --no-headers 2>/dev/null | awk '{print $1, $2; exit}')
  [ -n "${CFG_NAME:-}" ] && break; sleep 2
done
if [ -n "${CFG_NAME:-}" ]; then
  kubectl -n "$CFG_NS" patch configs.c9s.run "$CFG_NAME" --type merge -p \
    "{\"spec\":{\"deployment\":{\"resourcesByKind\":{\"arista_ceos\":{\"requests\":{\"cpu\":\"$CEOS_CPU\",\"memory\":\"$CEOS_MEM\"}},\"sonic-vm\":{\"requests\":{\"cpu\":\"$SONIC_CPU\",\"memory\":\"$SONIC_MEM\"}}}}}}"
  echo "cEOS requests set to $CEOS_CPU CPU, $CEOS_MEM memory; SONiC-VM to $SONIC_CPU CPU, $SONIC_MEM"
else
  echo "WARNING: Clabernetes config not found; set arista_ceos requests by hand (docs/TROUBLESHOOTING.md)"
fi

echo
echo "Ready. In lab files use:  image: ${REG_NAME}:5000/${REPO_TAG}"
echo "Deploy with:  sudo CLAB_KUBECONFIG=\$HOME/.kube/config containerlab --runtime c9s deploy -t <lab>.clab.yml"
