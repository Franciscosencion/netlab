# Changelog

## 0.7.0
- Deploy without configuration: **Configuration: None** boots switches with only their name,
  login, routing model and management API, from the design alone (the intent is not used).
- Ansible inventory download for a running lab, pointing at each device's SSH forward:
  `eos` group with `network_cli` and `arista.eos.eos`, Linux hosts, one group per role.
- The browser rechecks the UI files on every load, so an update can no longer leave stale
  JavaScript running (the cause of Destroy appearing to do nothing after an update).

## 0.6.0
- Themes: Light, Charcoal, Dark brown; terminals and pop-out windows follow the theme.
- Destroy on Clabernetes is verified: waits for the lab namespace to go, removes a leftover
  Topology, devices and namespace if needed, logs what it found, fails if anything remains.
- SSH forwards stop before a destroy.
- Deploy on a running lab reads **Redeploy** and asks first.

## 0.5.0
- Design canvas: multi-select (Shift/Ctrl-click, box select, Ctrl+A), group drag, bulk role and
  internet edits, zoom (wheel, buttons, keys) and pan (Space or middle drag), Fit.
- Topology: zoom and pan; terminal panel docks right or bottom with a resizable divider,
  remembered per browser; view re-fits on layout changes unless you zoomed.
- Per-device internet access (off by default). Hosts keep private ranges through the management
  network and drop the default route; cEOS gets a default route and DNS when on.

## 0.4.0
- Topology tab with terminals in the browser: tabbed sessions, several per device, pop-out
  windows, reconnect. PTY bridge over WebSocket; `kubectl exec` on Clabernetes.
- SSH from Windows: stable localhost port per device, `kubectl port-forward` supervisor,
  SSH-server check, downloadable SSH config.

## 0.3.0
- EVPN all-active multihoming: a host cabled to two or more leaves gets a Port-Channel, ESI,
  ES-import route target and LACP system ID derived from its LAG number; the host bonds with
  802.3ad. Optional `lag_id`. Proven with the `evpnmh` reference lab, including failover.

## 0.2.0
- Web UI and API (Starlette): labs, design canvas, intent editor, configs view, deploy/destroy
  jobs with logs, live device status, simulated runtime for demos.
- File store with a snapshot per save.

## 0.1.0
- Intent engine: design and intent models, deterministic allocation, eBGP underlay, routed host
  ports, EVPN-VXLAN tenants with anycast gateway and symmetric IRB, cEOS templates, lint,
  containerlab topology output, CLI. Golden tests against the `phase0` and `evpn1` labs.
