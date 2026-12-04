# netlab

Draw a network, declare what it should do, and get a running lab of Arista cEOS switches and
Linux hosts on Kubernetes, with terminals and SSH to every device.

- **Design**: which devices exist and how they are cabled, drawn in the browser.
- **Intent**: what the network should do (address and ASN pools, eBGP underlay, EVPN-VXLAN
  tenants, which host joins which network), written once in vendor-neutral YAML.
- **netlab** allocates addresses and ASNs, generates every device's config, and deploys the lab
  with [containerlab](https://containerlab.dev) on
  [Clabernetes](https://github.com/clabernetes/clabernetes) (or plain Docker).

![Topology tab with a terminal (screenshot from the simulated runtime)](docs/img/topology.png)

## What it does today

| Area | Supported |
| --- | --- |
| Devices | Arista cEOS (configs generated), Linux hosts; Cisco XRd can be drawn and deployed, configs come later |
| Underlay | eBGP with ECMP, one ASN per spine tier, one per leaf |
| Overlay | None (routed host ports) or EVPN-VXLAN: tenant VRFs, VLAN/VNI, anycast gateway, symmetric IRB, spines as route servers |
| Hosts | Single-homed, or multihomed to two or more leaves as an all-active EVPN Ethernet Segment with LACP |
| Per device | Image, role, internet access on or off |
| Configuration | Generated from intent, or none (management and SSH only) to configure by hand or with Ansible |
| Web UI | Design canvas (multi-select, zoom, pan), intent editor with field errors, generated configs, deploy/redeploy/destroy with logs, live state, tabbed and pop-out terminals, three themes |
| Access | Browser terminals; SSH from Windows through localhost ports; Ansible inventory for the lab |
| Checks | Schema, pool exhaustion, port reuse, interface names, VNI/VLAN uniqueness, BGP session symmetry |

Generated configs are pinned by golden tests: each example must render byte for byte to configs
that were first written by hand and proven in a running lab.

## Quick start

On a prepared machine (Docker, containerlab, kind cluster with Clabernetes and a local registry;
see [docs/INSTALL.md](docs/INSTALL.md)):

```bash
git clone https://github.com/<your-account>/netlab.git && cd netlab
python3 -m venv .venv && source .venv/bin/activate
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
examples/          phase0 (routed), evpn1 (EVPN-VXLAN), evpnmh (EVPN multihoming)
labs/reference/    hand-written reference labs and their check scripts
scripts/           install-tools.sh, c9s-cluster.sh, lab-check.sh
tests/             pytest suite, golden configs, browser checks (tests/ui)
docs/              documentation
```
