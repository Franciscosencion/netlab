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

helm upgrade --install --create-namespace --namespace c9s clabernetes \
  oci://ghcr.io/clabernetes/clabernetes/clabernetes -f "$DIR/c9s-values.yaml"
kubectl -n c9s rollout status deploy/clabernetes-manager --timeout=180s || kubectl -n c9s get pods

echo
echo "Ready. In lab files use:  image: ${REG_NAME}:5000/${REPO_TAG}"
echo "Deploy with:  sudo CLAB_KUBECONFIG=\$HOME/.kube/config containerlab --runtime c9s deploy -t <lab>.clab.yml"
