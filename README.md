# netlab

Draw a network, declare what it should do, and get a running lab of Arista cEOS switches and
Linux hosts on Kubernetes, with terminals and SSH to every device.

- **Design**: which devices exist and how they are cabled, drawn in the browser.
- **Intent**: what the network should do, written once in vendor-neutral YAML: a data center
  fabric (address and ASN pools, eBGP underlay, EVPN-VXLAN tenants), a branch site or a campus.
- **netlab** allocates addresses and ASNs, generates every device's config, and deploys the lab
  with [containerlab](https://containerlab.dev) on
  [Clabernetes](https://github.com/clabernetes/clabernetes) (or plain Docker).

![Topology tab with a terminal (screenshot from the simulated runtime)](docs/img/topology.png)

## What it does today

| Area | Supported |
| --- | --- |
| Devices | Arista cEOS (configs generated), Linux hosts; SONiC (VM, bare mode) and Cisco XRd can be drawn and deployed, configs come later |
| Data center | eBGP underlay with ECMP; overlay none (routed host ports) or EVPN-VXLAN: tenant VRFs, VLAN/VNI, anycast gateway, symmetric IRB, spines as route servers |
| Hosts | Single-homed, or multihomed to two or more leaves as an all-active EVPN Ethernet Segment with LACP |
| Branch | Medium branch of the Network Infrastructure Design series: VLANs in VRFs, VRRP gateways, rapid-pvst, phone-trunk user ports; identical to the series' Ansible output |
| Campus | Collapsed core (MLAG pair, anycast gateways), access port-channels, OSPF, WAN routers with eBGP to their own MPLS provider, local internet (firewall pair, external switches, external routers each on its own ISP) or backhauled |
| Per device | Image, role from the series' catalogue (or your own), internet access on or off; optional series naming standard check |
| Management | cEOS management in its own VRF (`mgmt`), so lab routing never competes with the management default |
| Configuration | Generated from intent, or none (management and SSH only) to configure by hand or with Ansible (inventory groups match the series' playbooks) |
| Web UI | Design canvas (multi-select, zoom, pan), intent editor with field errors, generated configs, deploy/redeploy/destroy with logs, live state, tabbed and pop-out terminals, three themes |
| Access | Browser terminals; SSH from Windows through localhost ports; Ansible inventory for the lab |
| Checks | Schema, pool exhaustion, port reuse, interface names, VNI/VLAN uniqueness, BGP session symmetry |

Generated configs are pinned by golden tests: data center examples render byte for byte to
configs first proven in a running lab, branch configs to the series' own Ansible output, and the
campus to configs proven on the cluster.

## Quick start

On a new machine, prepare it first, as your normal user and in this order (details in
[docs/INSTALL.md](docs/INSTALL.md)): `bash scripts/install-tools.sh`, reopen the terminal, import
the cEOS image, then `bash scripts/c9s-cluster.sh`. Then, with Python 3.11 or newer:

```bash
git clone https://github.com/<your-account>/netlab.git && cd netlab
python3 -m venv .venv && source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e '.[dev]'
pytest -q
netlab serve                     # open http://localhost:8080
```

No cluster yet? `netlab serve --fake-runtime` runs the whole UI with simulated deploys.

## Documentation

| Document | Contents |
| --- | --- |
| [docs/INSTALL.md](docs/INSTALL.md) | From a fresh Windows 11 PC to a running lab: WSL2, Docker, containerlab, cEOS, kind, registry, Clabernetes, netlab, sudo, SSH, after a reboot |
| [docs/USER-GUIDE.md](docs/USER-GUIDE.md) | The UI, design and intent reference, multihoming, allocation rules, internet access, CLI |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, engine pipeline, API, runtime details, known limits, plan for the React/FastAPI/PostgreSQL version |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | Every problem met so far, with cause and fix |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | Tests, the prove-then-generate workflow, adding platforms, UI work, releasing |
| [CHANGELOG.md](CHANGELOG.md) | Versions |

## Repository layout

```text
netlab/            engine, API, web UI, CLI
examples/          phase0 (routed), evpn1 (EVPN-VXLAN), evpnmh (EVPN multihoming),
                   evpnmlag (EVPN-VXLAN with MLAG leaf pairs),
                   evpnmix (MLAG and EVPN multihoming in one fabric),
                   evpnmcast (Layer 2 EVPN multicast),
                   evpnmcastmix (multicast on an MLAG pair and an Ethernet Segment),
                   evpnoism (Layer 3 EVPN multicast, OISM),
                   sonic1 (SONiC leaves under a cEOS spine, bare mode)
labs/reference/    hand-written reference labs and their check scripts
scripts/           install-tools.sh, c9s-cluster.sh, build-host-image.sh, build-sonic-image.sh, lab-check.sh
tests/             pytest suite, golden configs, browser checks (tests/ui)
docs/              documentation
```
