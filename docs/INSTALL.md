# Installing netlab

This guide takes a Windows 11 PC from nothing to a running Arista cEOS lab on Kubernetes,
driven from the netlab web UI. Every step was run on the reference setup below. On a native
Ubuntu host, skip step 1 and run the rest the same way.

| Piece | Version validated | Notes |
| --- | --- | --- |
| Windows 11 + WSL2 | WSL kernel 6.18 (microsoft-standard-WSL2) | Ubuntu 24.04 distribution |
| Host memory | 64 GB, 48 GB given to WSL | ~1–2 GB per cEOS node |
| Docker | Docker Engine inside Ubuntu | not Docker Desktop |
| containerlab | 0.83.0 | c9s runtime needs 0.80+ |
| kind | node image kindest/node v1.37.0 | Clabernetes needs Kubernetes 1.31+ |
| Clabernetes | 0.12.1 (Helm chart) | needs 0.11+ |
| Arista cEOS | cEOS64-lab 4.36.3.2M | 64-bit x86 image |
| Python | 3.12 (3.11+ works) | for netlab itself |

Time needed: about an hour, most of it downloads.

## Contents

1. [WSL2 and Ubuntu](#1-wsl2-and-ubuntu)
2. [Docker and containerlab](#2-docker-and-containerlab)
3. [The cEOS image](#3-the-ceos-image)
4. [Optional: a first lab on plain Docker](#4-optional-a-first-lab-on-plain-docker)
5. [Kubernetes tools](#5-kubernetes-tools)
6. [Cluster, registry and Clabernetes](#6-cluster-registry-and-clabernetes)
7. [netlab](#7-netlab)
8. [Let netlab run containerlab](#8-let-netlab-run-containerlab)
9. [First lab from the web UI](#9-first-lab-from-the-web-ui)
10. [SSH from Windows](#10-ssh-from-windows)
11. [After a reboot](#11-after-a-reboot)
12. [Removing everything](#12-removing-everything)

### The short version

Run these in order, inside Ubuntu, **as your normal user** (not with `sudo`: the scripts call sudo
themselves where they need it, and keep their files under your home folder):

```bash
bash scripts/install-tools.sh      # steps 2 and 5: Docker, containerlab, kubectl, helm, kind
#   close and reopen the terminal (docker group), then:
docker import cEOS64-lab-4.36.3.2M.tar.xz ceos:4.36.3.2M   # step 3 (import, not load)
bash scripts/c9s-cluster.sh        # step 6: kind cluster, registry, images, Clabernetes
# step 7: netlab itself (Python 3.11+), then steps 8 and 9
```

`c9s-cluster.sh` stops with a message if a tool from `install-tools.sh` or the cEOS image is
missing. The manual steps below show what each script does.

---

## 1. WSL2 and Ubuntu

**Check virtualization is on.** Task Manager → Performance → CPU must show
*Virtualization: Enabled*. If not, enable Intel VT-x or AMD-V (SVM) in the BIOS/UEFI.

**Install WSL2 with Ubuntu.** In PowerShell *as Administrator*:

```powershell
wsl --install -d Ubuntu-24.04
```

If it answers `Invalid distribution name`, list the names WSL offers with `wsl --list --online` and
use the newest Ubuntu LTS from that list (`Ubuntu-24.04`, or `Ubuntu`). Use Ubuntu 22.04 or newer:
20.04 ships Python 3.8, and netlab needs 3.11 or newer.

Reboot. Ubuntu opens and asks for a Linux user name and password. Then, back in PowerShell:

```powershell
wsl --update
wsl -l -v          # Ubuntu-24.04 must show VERSION 2
```

**Give WSL enough memory.** WSL takes half the RAM by default. Create
`C:\Users\<you>\.wslconfig`:

```ini
[wsl2]
memory=48GB
swap=8GB
```

**Turn on systemd** inside Ubuntu if it is not already (new Ubuntu images usually have it):

```bash
cat /etc/wsl.conf          # should contain the two lines below
sudo nano /etc/wsl.conf    # add them if missing
```

```ini
[boot]
systemd=true
```

Apply both changes with `wsl --shutdown` in PowerShell, then reopen Ubuntu. Check with `free -g`
(about 48 GB total).

> Keep all lab files in Ubuntu's own filesystem (`~/labs`, `~/netlab`), not under `/mnt/c`.
> Access across to the Windows drive is much slower, and Windows line endings break scripts.

## 2. Docker and containerlab

```bash
sudo apt update && sudo apt upgrade -y
curl -sL https://containerlab.dev/setup | sudo -E bash -s "all"
sudo usermod -aG docker $USER
```

The setup script installs Docker Engine, containerlab and the GitHub CLI. Close and reopen the
Ubuntu terminal so the `docker` group applies, then check:

```bash
docker run --rm hello-world
containerlab version
```

Use Docker installed inside Ubuntu, not Docker Desktop: containerlab needs direct control of the
container network namespaces.

## 3. The cEOS image

cEOS is not on a public registry; you need a free Arista account.

1. Sign in at arista.com → Support → Software Download → EOS → Active Releases →
   *your release* → cEOS-lab.
2. Download **`cEOS64-lab-<version>.tar.xz`** (64-bit x86). Not `cEOS-lab` (32-bit) and not
   `cEOSarm-lab` (ARM). Optionally also the `.sha512sum` file.
3. Import it (use `docker import`, **not** `docker load`; cEOS is a filesystem archive):

```bash
mkdir -p ~/images && cd ~/images
cp /mnt/c/Users/<you>/Downloads/cEOS64-lab-4.36.3.2M.tar.xz* .
sha512sum -c cEOS64-lab-4.36.3.2M.tar.xz.sha512sum     # optional
docker import cEOS64-lab-4.36.3.2M.tar.xz ceos:4.36.3.2M
docker images | grep ceos
```

The tag `ceos:4.36.3.2M` is what the examples use. If you use another version, keep the same
`ceos:<version>` form and change `defaults.ceos.image` in the designs.

## 4. Optional: a first lab on plain Docker

This proves cEOS boots before Kubernetes is involved. From the repository (step 7 clones it, or
copy the script):

```bash
bash labs/reference/phase0-lab.sh             # writes ~/labs/phase0
cd ~/labs/phase0
sudo containerlab deploy -t phase0.clab.yml
docker exec -it clab-phase0-leaf1 Cli -c "show ip bgp summary"   # 2 sessions Established
docker exec clab-phase0-h1 ping -c3 192.168.20.12                 # replies
sudo containerlab destroy -t phase0.clab.yml --cleanup
```

## 5. Kubernetes tools

```bash
curl -LO "https://dl.k8s.io/release/$(curl -Ls https://dl.k8s.io/release/stable.txt)/bin/linux/amd64/kubectl"
sudo install kubectl /usr/local/bin/ && rm kubectl
curl -fsSL https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash
curl -Lo kind https://github.com/kubernetes-sigs/kind/releases/latest/download/kind-linux-amd64
sudo install kind /usr/local/bin/ && rm kind

# kind needs more file watches than WSL allows by default; persist the setting
printf 'fs.inotify.max_user_watches=524288\nfs.inotify.max_user_instances=512\n' | sudo tee /etc/sysctl.d/99-netlab.conf
sudo sysctl --system
```

## 6. Cluster, registry and Clabernetes

**Before you run it:** steps 2, 3 and 5 are done (or `scripts/install-tools.sh` has run and you
reopened the terminal), `docker ps` works without sudo, and `docker images` lists the cEOS image.
The script checks all of this first and says what is missing.

Run it from the repository, as your normal user (not with `sudo`):

```bash
bash scripts/c9s-cluster.sh
```

It is safe to re-run, and does six things:

1. **Writes a kind cluster config** (`~/labs/c9s/kind-c9s.yaml`) that turns on containerd's
   registry folder (`config_path = "/etc/containerd/certs.d"`) and mounts
   `~/labs/c9s/certs.d` into the node. kind's own image does not set `config_path`, so without
   this the node cannot be told how to reach a local HTTP registry.
2. **Creates a single-node kind cluster** named `c9s` (Kubernetes 1.37 at the time of writing).
3. **Starts a local registry** container `kind-registry` (`registry:2`) on the `kind` Docker
   network, published on `localhost:5001`, and tells containerd to pull `kind-registry:5000` over
   plain HTTP.
4. **Pushes cEOS** to it as `localhost:5001/ceos:4.36.3.2M`. Inside the cluster this is
   `kind-registry:5000/ceos:4.36.3.2M`. Override the source image with
   `CEOS_IMAGE=ceos:<version> bash scripts/c9s-cluster.sh`.
5. **Builds the netlab-host image** (`images/netlab-host`, Alpine with iperf, tcpdump, iproute2
   and SSH, about 20 MB) and pushes it as `kind-registry:5000/netlab-host:1.0`, the default image
   of Linux hosts. It needs to reach the Alpine package mirror once. Rebuild it on its own with
   `bash scripts/build-host-image.sh`.
6. **Installs Clabernetes** with Helm from `oci://ghcr.io/clabernetes/clabernetes/clabernetes`,
   with `globalConfig.imagePull.registryMetadataTrust` allowing plain HTTP to `kind-registry:5000`.

**Why a registry is required.** Clabernetes reads every node image's manifest from a registry
before it creates the pod. Images loaded straight into the node with `kind load` are rejected
with `UNAUTHORIZED ... library/ceos`. The registry plus the metadata trust setting fixes that.

Check:

```bash
kubectl get nodes                                   # c9s-control-plane Ready
kubectl -n c9s get pods                             # clabernetes-manager pods Running
docker exec c9s-control-plane containerd config dump 2>/dev/null | grep "config_path = '/etc"
```

## 7. netlab

```bash
cd ~
git clone https://github.com/<your-account>/netlab.git
cd netlab
python3 --version             # 3.11 or newer (Ubuntu 24.04 has 3.12)
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip   # older pip cannot install this project in editable mode
pip install -e '.[dev]'
pytest -q                     # all tests pass; no cluster needed
```

Install in editable mode (`-e`) from the clone: the UI's "Start from example" list reads the
`examples/` folder of the repository.

Every new terminal needs `source ~/netlab/.venv/bin/activate` before using `netlab`.
Add it to `~/.bashrc` if you like.

## 8. Let netlab run containerlab

containerlab needs root, and the web server cannot type a password. Allow containerlab (and only
containerlab) without one:

```bash
which containerlab                         # usually /usr/bin/containerlab
sudo visudo -f /etc/sudoers.d/netlab
```

Put exactly this one line in the file, with your user name and the path from `which`. No
comments or notes on the same line, or visudo reports a syntax error:

```
francisco ALL=(root) NOPASSWD:SETENV: /usr/bin/containerlab
```

`SETENV` lets netlab pass `CLAB_KUBECONFIG` through sudo. Test without a cached password:

```bash
sudo -k; sudo -n containerlab version      # prints the version, no password prompt
```

If visudo says *syntax error* and asks *What now?*, press `e` to edit again; never save a broken
file.

## 9. First lab from the web UI

```bash
cd ~/netlab && source .venv/bin/activate
netlab serve                               # http://localhost:8080
```

Open **http://localhost:8080** in a Windows browser (WSL forwards localhost).

1. **New lab** → name `dc1` → start from *Example: evpnmh* → **Create lab**.
2. **Configs** → **Generate configs**: *All checks passed*.
3. **Lab** → Runtime *Clabernetes (Kubernetes)*, cEOS image `kind-registry:5000/ceos:4.36.3.2M`
   → **Deploy**. Watch the job log; devices go green in about two minutes.
4. **Topology** → click a device to open its terminal.

`netlab serve --fake-runtime` runs the whole UI without deploying anything, which is handy for
trying designs on a machine without the cluster.

## Optional: SONiC nodes

SONiC runs as a VM inside its container (vrnetlab), so the cluster needs KVM.

**1. Check KVM.** In Ubuntu, and inside the kind node:

```bash
ls -l /dev/kvm                                    # must exist (crw-rw---- root kvm)
docker exec c9s-control-plane ls -l /dev/kvm      # the kind node must see it too
```

If `/dev/kvm` is missing in Ubuntu, nested virtualization is off: add `nestedVirtualization=true`
under `[wsl2]` in `C:\Users\<you>\.wslconfig`, then `wsl --shutdown` and reopen Ubuntu (Windows 11
only; virtualization must be enabled in the BIOS). If it is missing only in the kind node, recreate
the cluster (`kind delete cluster --name c9s`, then `bash scripts/c9s-cluster.sh`).

**2. Download a SONiC image.** From the SONiC Azure pipeline (linked from
https://containerlab.dev/manual/kinds/sonic-vm/), pick a release branch build such as 202505 for the
`vs` platform, and download `sonic-vs.img.gz` (about 1 GB) into `~/images`.

**3. Build and push it:**

```bash
bash scripts/build-sonic-image.sh ~/images/sonic-vs.img.gz 202505
```

This clones srl-labs/vrnetlab, builds the VM container with `make`, and pushes it as
`kind-registry:5000/sonic-vm:202505` and `:latest`. Re-run `bash scripts/c9s-cluster.sh` once, so
the cluster reserves 4 GB per SONiC pod. Then create a lab from the **sonic1** example and deploy it
in bare mode.

## 10. SSH from Windows

On the **Lab** tab, **Turn on SSH access**. Each device gets a port on localhost (22001, 22002,
…; each lab keeps its own block of 100). From Windows Terminal or PowerShell:

```powershell
ssh admin@localhost -p 22001               # cEOS login: admin / admin
```

**Download SSH config** and append it to `C:\Users\<you>\.ssh\config` to use names instead:
`ssh dc1-iedub02-lf01`. The table on the Lab tab shows *ready* once the device's SSH server answers.

## 11. After a reboot

`wsl --shutdown`, a Windows restart or a WSL update stops everything. To come back:

```bash
kubectl get nodes          # Ready? The cluster restarted with Docker.
docker ps | grep kind-registry   # the registry restarts on its own (restart=always)
```

If the node is missing or not Ready, rebuild with `bash ~/netlab/scripts/c9s-cluster.sh`
(a few minutes; cEOS is already in the registry). Then:

```bash
cd ~/netlab && source .venv/bin/activate && netlab serve
```

Labs and designs are kept in `~/.netlab/labs/`. Running devices do not survive a cluster
rebuild; deploy them again from the Lab tab.

## 12. Removing everything

```bash
kind delete cluster --name c9s
docker rm -f kind-registry
rm -rf ~/labs/c9s ~/.netlab             # lab store: designs, intents, revisions
sudo rm /etc/sudoers.d/netlab /etc/sysctl.d/99-netlab.conf
```

To remove WSL entirely: `wsl --unregister Ubuntu-24.04` in PowerShell (deletes the distribution
and everything in it).
