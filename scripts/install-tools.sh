#!/usr/bin/env bash
# Installs the tools netlab needs inside WSL2 Ubuntu (or any Ubuntu 22.04/24.04 host):
#   Docker + containerlab, kubectl, helm, kind, and the kernel settings kind needs.
# Safe to re-run. Follows docs/INSTALL.md steps 2 and 5; read those for what each part does.
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
  echo "Run this as your normal user, not with sudo: it calls sudo itself and adds you to the" >&2
  echo "docker group.   bash scripts/install-tools.sh" >&2
  exit 1
fi
. /etc/os-release 2>/dev/null || true
if [ "${ID:-}" = ubuntu ] && [ "${VERSION_ID%%.*}" -lt 22 ] 2>/dev/null; then
  echo "Warning: Ubuntu ${VERSION_ID}. netlab needs Python 3.11+, which Ubuntu 20.04 does not ship;" >&2
  echo "use an Ubuntu 22.04 or 24.04 WSL distribution (docs/INSTALL.md step 1)." >&2
fi

if ! command -v containerlab >/dev/null; then
  echo "== Docker + containerlab"
  curl -sL https://containerlab.dev/setup | sudo -E bash -s "all"
  sudo usermod -aG docker "$USER"
  echo "   You were added to the docker group: close and reopen this terminal after the script."
fi

if ! command -v kubectl >/dev/null; then
  echo "== kubectl"
  curl -fsSLO "https://dl.k8s.io/release/$(curl -fsSL https://dl.k8s.io/release/stable.txt)/bin/linux/amd64/kubectl"
  sudo install kubectl /usr/local/bin/ && rm kubectl
fi

if ! command -v helm >/dev/null; then
  echo "== helm"
  curl -fsSL https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash
fi

if ! command -v kind >/dev/null; then
  echo "== kind"
  curl -fsSLo kind https://github.com/kubernetes-sigs/kind/releases/latest/download/kind-linux-amd64
  sudo install kind /usr/local/bin/ && rm kind
fi

echo "== kernel settings for kind (persisted in /etc/sysctl.d/99-netlab.conf)"
printf 'fs.inotify.max_user_watches=524288\nfs.inotify.max_user_instances=512\n' | sudo tee /etc/sysctl.d/99-netlab.conf >/dev/null
sudo sysctl -q --system

echo
containerlab version | head -3 || true
kubectl version --client 2>/dev/null | head -1 || true
helm version --short || true
kind version || true
echo "Done. Next: import the cEOS image (docs/INSTALL.md step 3), then run scripts/c9s-cluster.sh."
