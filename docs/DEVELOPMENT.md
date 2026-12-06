# Development

## Layout

```text
netlab/                 Python package (engine, API, UI, CLI)
  templates/ceos/       Jinja2 templates for Arista cEOS
  api/static/           web UI: index.html, app.js, app.css, term.js, term.html
examples/               design.yaml + intent.yaml pairs: phase0, evpn1, evpnmh, evpnmlag, evpnmix, evpnmcast, evpnmcastmix, evpnoism
labs/reference/         hand-written labs and their check scripts (the source of golden configs)
scripts/                install-tools.sh, c9s-cluster.sh, lab-check.sh
tests/                  pytest suite (no cluster needed)
tests/golden/<lab>/     proven configs; rendered output must match byte for byte
tests/ui/               browser acceptance checks (Playwright)
docs/                   install, user guide, architecture, troubleshooting
```

## Running the tests

```bash
source .venv/bin/activate
pytest -q                                  # engine, API, terminals, SSH, destroy, internet
```

The suite needs no cluster: runtime tests use stand-in `sudo`, `containerlab` and `kubectl`
scripts on `PATH`, and terminals run a real shell in a pseudo-terminal through the WebSocket
handler.

Browser checks (optional, need Playwright):

```bash
pip install playwright && playwright install chromium
bash tests/ui/run.sh                       # starts a simulated-runtime server per check
```

They stub xterm.js and the terminal WebSocket, so they need neither internet nor a lab, and they
save screenshots to `/tmp/netlab-shots`.

## How a feature gets in: prove, then generate

Every protocol feature followed the same path, and new ones should too:

1. **Hand-write a reference lab** in `labs/reference/<name>-lab.sh` with full device configs,
   plus `<name>-check.sh` that proves it (sessions, routes, MACs, pings, failover).
2. **Run it** on Clabernetes until every check passes.
3. **Copy its configs** into `tests/golden/<name>/` and write `examples/<name>/design.yaml` and
   `intent.yaml` that describe the same lab.
4. **Extend models, engine and templates** until `render(examples/<name>)` equals the golden
   configs byte for byte, without changing any older golden output.
5. **Add tests** for allocation, larger fabrics and every input the feature must reject.

| Reference lab | Proves | Golden test |
| --- | --- | --- |
| `phase0` | eBGP underlay, routed host ports, ECMP | `tests/test_engine.py` |
| `evpn1` | EVPN-VXLAN, tenant VRF, anycast gateway, symmetric IRB | `tests/test_evpn.py` |
| `evpnmh` | EVPN all-active multihoming, LACP, failover | `tests/test_multihoming.py` |
| `evpnmlag` | EVPN-VXLAN with MLAG leaf pairs, proven on a cluster | `tests/test_mlag.py` |
| `evpnmix` | One MLAG pair and one EVPN multihoming pair, proven on a cluster | `tests/test_mlag.py` |
| `evpnmcast` | Layer 2 EVPN multicast, the article's lab (golden, not yet proven on a cluster) | `tests/test_l2_multicast.py` |
| `evpnmcastmix` | Layer 2 EVPN multicast, receiver on an MLAG pair, source on an Ethernet Segment (golden, not yet proven) | `tests/test_l2_multicast.py` |
| `evpnoism` | Layer 3 EVPN multicast (OISM), the Part 2 lab (golden, not yet proven) | `tests/test_oism.py` |

## Adding a platform

1. Add an entry to `PLATFORMS` in `netlab/platforms.py`: containerlab kind, default image,
   interface name pattern, native interface naming, template folder.
2. Add `netlab/templates/<platform>/` with a `main.j2` that includes the feature templates.
3. Prove a reference lab with that platform, then add golden tests as above.

XRd is in the catalogue with `templates=None`, so designs can include it but rendering stops
with a clear message until its templates exist (planned for MPLS L3VPN).

## Working on the UI

```bash
netlab serve --fake-runtime --port 8080
```

The simulated runtime fakes deploys and device states and gives each terminal a local shell, so
the whole UI works on any machine. All colours come from CSS variables in the three theme blocks
at the top of `app.css`; add a theme by adding a block and an option in the header picker.

## Releasing

1. Bump `version` in `pyproject.toml` and `netlab/__init__.py`.
2. Add a section to `CHANGELOG.md`.
3. `pytest -q` and `bash tests/ui/run.sh` must pass.
4. Commit, tag `vX.Y.Z`, push with tags.
