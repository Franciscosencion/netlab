# Troubleshooting

Problems met while building and running netlab, with their causes and fixes.

## Installing

### `yaml: line N: mapping values are not allowed in this context` from containerlab
**Cause:** the file passed to `containerlab deploy -t` is not a topology. In our case the
download of a lab *script* had been saved under the topology's name.
**Fix:** `head -5 <file>`; a topology starts with `name:`. Run the script to generate the
topology, then deploy that. Also check for Windows line endings: `cat -A file | head` shows `^M`
at line ends; fix with `sed -i 's/\r$//' file`.

### cEOS image does not start or `docker load` fails
**Cause:** cEOS is a filesystem archive, not a Docker image export.
**Fix:** `docker import cEOS64-lab-<ver>.tar.xz ceos:<ver>`. Use the 64-bit `cEOS64-lab` file on
x86 PCs.

### visudo: `syntax error` and `What now?`
**Cause:** anything besides the rule on the line, for example a copied note.
**Fix:** press `e`, make the line exactly
`<user> ALL=(root) NOPASSWD:SETENV: /usr/bin/containerlab`, save. Never choose to save anyway.

### Yellow banner: *Deploys need passwordless sudo for containerlab*
**Fix:** [INSTALL.md step 8](INSTALL.md#8-let-netlab-run-containerlab). Test with
`sudo -k; sudo -n containerlab version`. If `which containerlab` is not `/usr/bin/containerlab`,
use that path in the rule.

### `error: externally-managed-environment` from pip
**Cause:** Ubuntu 24.04 does not let pip install into the system Python.
**Fix:** activate netlab's virtual environment first: `source ~/netlab-repo/.venv/bin/activate`
(create it once with `python3 -m venv .venv`). Install Ansible into the same environment.

## Kubernetes and Clabernetes

### `ResolveManifest ... index.docker.io/v2/library/ceos ... UNAUTHORIZED`
**Cause:** Clabernetes resolves every image's manifest from a registry before creating pods.
A bare `ceos:<ver>` means Docker Hub; `kind load docker-image` does not help.
**Fix:** use the local registry: `scripts/c9s-cluster.sh`, and deploy with image
`kind-registry:5000/ceos:<ver>` (the Lab tab's cEOS image field).

### Node cannot pull from `kind-registry:5000` (HTTP vs HTTPS errors)
**Cause:** containerd in the kind node does not read `/etc/containerd/certs.d` unless
`config_path` is set; kind's default config leaves it empty.
**Check:** `docker exec c9s-control-plane containerd config dump 2>/dev/null | grep config_path`
must show `/etc/containerd/certs.d` (an empty `config_path = ''` on another line is a different
plugin and is fine).
**Fix:** recreate with `scripts/c9s-cluster.sh` (sets it at cluster creation). On a running
node, append to `/etc/containerd/config.toml` (version-2 format) and restart containerd:
```bash
printf '\n[plugins."io.containerd.grpc.v1.cri".registry]\n  config_path = "/etc/containerd/certs.d"\n' | \
  docker exec -i c9s-control-plane tee -a /etc/containerd/config.toml
docker exec c9s-control-plane systemctl restart containerd
```

### Cluster gone after a reboot or `wsl --shutdown`
**Fix:** `kubectl get nodes`; if missing or not Ready, `bash scripts/c9s-cluster.sh`. Labs need
deploying again.

### `kind create cluster` fails with too many open files / inotify errors
**Fix:** `sudo sysctl -w fs.inotify.max_user_watches=524288 fs.inotify.max_user_instances=512`
(persisted by `scripts/install-tools.sh`).

### Big lab times out; some pods stay `Pending`

`Timed out after 10m0s waiting for clabernetes lab ...` with a list of notready nodes, and
`kubectl -n c9s-<lab> get pods` shows some pods `Pending` for minutes. Kubernetes cannot place
them: Clabernetes reserves 1 CPU and 2 GiB per cEOS by default, so on one 16-CPU node the CPU
requests fill up at about 15 cEOS (`kubectl describe node c9s-control-plane | grep -A6
"Allocated resources"` shows cpu near 100%). Lower the cEOS requests in the Clabernetes config
(`scripts/c9s-cluster.sh` does this on a new cluster):

```bash
read NS NAME < <(kubectl get configs.c9s.run -A --no-headers | awk '{print $1, $2; exit}')
kubectl -n "$NS" patch configs.c9s.run "$NAME" --type merge -p \
  '{"spec":{"deployment":{"resourcesByKind":{"arista_ceos":{"requests":{"cpu":"250m","memory":"1Gi"}}}}}}'
```

Destroy the lab and deploy it again. A request is only a reservation: cEOS still uses more CPU
while it boots.

### MLAG stays `Inactive`, negotiation `Connecting`

The peer-link is up and the peers ping each other, but `show mlag` never goes Active. A capture on
Vlan4094 (`bash sudo tcpdump -ni vlan4094 port 4432`) shows SYNs answered by SYN-ACKs that are
never acknowledged. Inside the Clabernetes pod, the container's firewall (INPUT policy DROP) drops
MLAG's TCP replies: EOS lets in MLAG traffic to port 4432 and established connections, but these
replies come from 4432 and conntrack does not mark them as established. netlab's campus core and MLAG leaf configs
(0.15.2 and later) add an on-boot event handler that lets them in. By hand, on both peers:

```
bash sudo iptables -I INPUT 1 -p tcp --sport 4432 -j ACCEPT
```

## Labs

### IGMP snooping state not synced between MLAG peers

`show ip igmp snooping groups mlag` stays empty on the peer, and a capture on Vlan4094 shows SYNs to
TCP ports 5541 and 50007 answered by SYN-ACKs that never complete. It is the same container
firewall issue as MLAG's port 4432: the replies are dropped. netlab's MLAG configs (0.25.2 and
later) let all three ports in with the `netlab-mlag-replies` event handler. By hand, on both peers:

```text
bash for p in 5541 50007; do sudo iptables -I INPUT 1 -p tcp --sport $p -j ACCEPT; done
```

### Devices restart after Destroy
**Cause seen:** Deploy was pressed while the lab was running; a deploy rebuilds every device.
Since 0.6 Deploy reads **Redeploy** on a running lab and asks first.
**If it happens without a redeploy:** read the destroy job log. netlab verifies the namespace is
gone and logs anything left behind; Clabernetes rebuilds devices from a surviving `Topology`.
Check by hand:
```bash
kubectl -n c9s-<lab> get topologies.c9s.run,nodes.c9s.run,deployments,pods
kubectl -n c9s-<lab> delete topologies.c9s.run --all
kubectl delete namespace c9s-<lab>
```

### Configs tab: `attachment: host 'h1' is not in the design`
**Cause:** the Configs tab reads the *saved* design; new hosts were drawn but not saved, or the
name differs (`H1`, `host1`).
**Fix:** Save design (Ctrl+S), check device names in the side panel.

### `host h1: expected exactly one link` (versions before 0.3)
Multihoming arrived in 0.3. Update. Since then two or more links from a host to different leaves
make it multihomed automatically.

### Multihomed host: bond does not come up
**Check:** in the host's terminal `cat /proc/net/bonding/bond0`: both links in one aggregator,
partner MAC `00:00:00:00:00:NN`.
**Fix if `ip link add bond0` failed during deploy:** load the module on the WSL host with
`sudo modprobe bonding` and redeploy.

### First ping takes seconds, later pings are fast
ARP and EVPN MAC learning on first contact. Normal once; investigate only if it repeats.

### A host cannot reach the internet
Internet access is off by default (0.5+). Tick **Internet access** for the device, save, redeploy.

### Two hosts in different tenants cannot ping each other
Expected: each tenant is its own VRF. Put the networks in one tenant to route between them.

## Web UI

### Terminal says it could not load the terminal component
xterm.js loads from cdn.jsdelivr.net. Check the PC's internet access, or use SSH (Lab tab) or
`kubectl exec` meanwhile.

### SSH table shows *port open, but no SSH server answered*
The forward works but the device has no SSH server (possible for some Linux host images). Use
the browser terminal for that device.

### `ssh` from Windows warns about a changed host key
Lab devices are rebuilt with new keys on the same ports. The downloaded SSH config turns host
key checks off for lab hosts; with plain `ssh admin@localhost -p ...` remove the old key with
`ssh-keygen -R "[localhost]:22001"`.

### The page still shows old behaviour after updating, or a button does nothing
Restart `netlab serve` (Ctrl+C, run again). Since 0.7 the browser rechecks the UI files on every
load; with an older version, hard-refresh with Ctrl+F5. Before 0.7 a cached script could leave
buttons such as Destroy doing nothing.

### Ansible: `Download Ansible inventory` is missing or returns an error
The inventory points at the SSH forwards, so turn on **SSH access** on the Lab tab first.
