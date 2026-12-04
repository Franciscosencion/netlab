# Architecture

netlab owns design, intent and config generation. Kubernetes and Clabernetes only run what it
produces. That boundary keeps the network logic testable without a cluster and lets the runtime
change underneath.

```text
 Browser (plain JS + SVG, xterm.js)
   │  HTTP (JSON, YAML)          WebSocket (terminal)
   ▼
 netlab API  (Starlette + uvicorn, netlab/api/app.py)
   ├── Store            ~/.netlab/labs/<lab>/{design,intent}.yaml, revisions/, build/
   ├── Engine           models → allocate → resolve → lint → render (no I/O)
   ├── Jobs             deploy/destroy as background subprocesses, logs in memory
   ├── Terminal bridge  PTY ↔ WebSocket; kubectl exec / docker exec
   └── SSH forwards     kubectl port-forward / TCP relay on 127.0.0.1:22xxx
   │
   ▼  sudo -n containerlab [--runtime c9s] deploy|destroy -t build/<lab>.clab.yml
 containerlab  ──►  Kubernetes API  ──►  Clabernetes controller  ──►  one pod per device
                                                                      (cEOS, XRd, Linux)
```

## Packages

| Module | Owns | Must not |
| --- | --- | --- |
| `netlab/models.py` | `Design` and `FabricIntent` schemas (Pydantic, strict: unknown keys rejected) | do I/O |
| `netlab/platforms.py` | Platform catalogue: containerlab kind, default image, interface naming, template folder | hold config text |
| `netlab/engine.py` | Fit checks, allocation, resolution into `SwitchModel` / `HostModel` | know about files, HTTP or Kubernetes |
| `netlab/lint.py` | Cross-device checks: duplicate IPs, BGP session symmetry | |
| `netlab/render.py` | Jinja2 configs, host exec commands, containerlab topology, allocations file; bare configs and topology from the design alone | |
| `netlab/ansible.py` | Ansible inventory from the design and the SSH forward ports | |
| `netlab/branch.py` | Branch intent resolver: sides, trunks, user ports, VRRP and STP per device, matching the series' Ansible example | |
| `netlab/campus.py` | Campus intent resolver: MLAG core pair, access port-channels, OSPF, WAN and internet BGP, lab provider | |
| `netlab/roles.py` | Role catalogue (role, label, naming code, Ansible group, tier) and compact-name parsing | |
| `netlab/templates/ceos/` | `base`, `interfaces`, `underlay_ebgp` (overlay none), `bgp_evpn`, `main` | contain logic beyond formatting |
| `netlab/store.py` | File store with a numbered snapshot per save | |
| `netlab/runtime.py` | containerlab command lines, device status from kubectl/docker JSON | |
| `netlab/terminal.py` | Exec command per runtime, PTY session | |
| `netlab/forward.py` | Stable SSH ports per lab and node, kubectl port-forward supervisor, TCP relay, SSH config | |
| `netlab/api/app.py` | HTTP + WebSocket API, jobs, destroy verification | render configs itself |
| `netlab/api/static/` | `index.html`, `app.js`, `app.css`, `term.js`, `term.html` | |
| `netlab/cli.py` | `validate`, `render`, `deploy`, `destroy`, `serve` | |

## Engine pipeline

1. **Validate** both documents (Pydantic). Links reference real nodes, ports are used once,
   interface names match the platform, VNIs/VLANs unique, attachments inside their prefixes.
2. **Fit check** design against intent: same lab name, every switch role has an ASN, every
   platform used by a switch has templates, attached hosts exist and are hosts.
3. **Allocate** loopbacks, VTEPs, /31s and ASNs deterministically (natural name order).
4. **Resolve** into one model per switch (interfaces, BGP neighbours, EVPN neighbours, VLANs,
   VRFs, Port-Channels with Ethernet Segments) and per host (address, routes, bond members).
5. **Lint** the models together.
6. **Render**: Jinja2 per platform; Linux hosts get containerlab `exec` commands.

Golden tests pin the output: configs rendered from `examples/<lab>` must equal, byte for byte,
the hand-written configs in `tests/golden/<lab>` that were first proven in a running lab.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/system` | Tools found, sudo status, runtimes, examples |
| GET | `/api/platforms` | Platform catalogue |
| GET | `/api/roles` | Role catalogue |
| GET, POST | `/api/labs` | List labs, create one (optionally from an example) |
| GET, DELETE | `/api/labs/{lab}` | Design (JSON + YAML), intent YAML, revision, deployment |
| PUT | `/api/labs/{lab}/design` | Save design (JSON); 422 with field errors |
| PUT | `/api/labs/{lab}/intent` | Save intent (YAML text); 422 with field errors |
| POST | `/api/labs/{lab}/render` | Configs, allocations, lint, topology, per-switch summary |
| POST | `/api/labs/{lab}/deploy`, `/destroy` | Start a job: `{runtime, images, config}` (`config`: `intent` or `bare`); 409 if one is running |
| GET | `/api/labs/{lab}/job` | Latest job with log |
| GET | `/api/labs/{lab}/status` | Per-device state and shell hints |
| GET, POST | `/api/labs/{lab}/ssh` | SSH forwards: status, `{enabled: true/false}` |
| GET | `/api/labs/{lab}/ssh/config` | OpenSSH config snippet (`?os=linux` for `/dev/null`) |
| GET | `/api/labs/{lab}/ansible/inventory` | Ansible inventory for the running lab; 400 until SSH access is on |
| WS | `/api/labs/{lab}/nodes/{node}/terminal?cols=&rows=` | Terminal. Client sends `{"t":"in","d":...}` and `{"t":"resize","cols","rows"}`; server sends raw bytes |

## Runtime details

- **Deploy** writes `build/` fresh, records `build/deployed.json` (runtime, images, revision,
  topology path, config mode), then runs `sudo -n [CLAB_KUBECONFIG=...] containerlab [--runtime c9s] deploy -t
  ... --reconfigure` with passwordless sudo for containerlab only.
- **Status** on c9s reads `kubectl get pods -n c9s-<lab> -o json`; pod names are
  `<node>-<replicaset>-<pod>`. On Docker it reads `docker ps --filter label=containerlab=<lab>`.
- **Destroy** stops SSH forwards, runs `containerlab destroy --cleanup`, then on c9s waits for
  namespace `c9s-<lab>` to disappear. After 10 s it lists what is left, deletes
  `topologies.c9s.run` first (Clabernetes owns devices compiled from a Topology and would rebuild
  them), then nodes, links and the namespace. Success only when the namespace is gone.
- **Terminals** on c9s: `kubectl exec -it deploy/<node> -c <container with "primary" in its
  name> -- Cli` (cEOS) or a login shell (hosts). On Docker: `docker exec -it clab-<lab>-<node>`.
- **SSH forwards** bind 127.0.0.1 inside WSL; WSL forwards localhost to Windows. Ports: block of
  100 per lab from 22000, kept in `~/.netlab/labs/<lab>/ssh.json`.
- **Internet off** for hosts keeps private ranges via the management gateway and deletes the
  default route; deleting it outright could cut the pod's path to the Kubernetes API.

- **UI files** are served with `Cache-Control: no-cache`, so the browser revalidates them on every
  load and never runs JavaScript cached from an older version.

## Known limits of the current version

| Area | Today | Planned |
| --- | --- | --- |
| UI | Plain JavaScript and SVG, no build step | React + React Flow (see below) |
| Store | Files under `~/.netlab`, single user | PostgreSQL with revisions |
| Jobs | In-process, logs in memory (lost on restart) | Worker queue (arq + Redis), persisted logs |
| Intent editing | YAML text | Schema-driven forms plus YAML |
| Allocation | Recomputed each render | Stored per revision so edits do not shift addresses |
| Platforms | cEOS rendered; XRd deployable, not rendered | XRd templates for MPLS L3VPN |
| Terminal component | xterm.js from cdn.jsdelivr.net | Bundled with the front end |

## Moving to the planned architecture

The design document's target stack is React + React Flow on the front, FastAPI + PostgreSQL +
a job worker on the back. The current code was built so that move replaces layers, not logic:

1. **Keep the engine as is.** `models`, `platforms`, `engine`, `lint`, `render`, `templates` have
   no web or storage dependencies and are covered by the golden tests. Move them into their own
   package if needed, but do not change behaviour while migrating.
2. **Keep the API contract.** The table above is the contract the UI uses. FastAPI can serve the
   same paths and payloads; Starlette and FastAPI share the request, WebSocket and lifespan
   model, so `app.py` handlers port almost line for line. Keep `tests/test_api.py`,
   `test_terminal_ssh.py`, `test_real_runtime.py` and `test_destroy.py` passing against the new
   server: they are the acceptance tests.
3. **Swap the store.** Implement the `Store` methods (`list`, `read`, `load`, `create`,
   `save_design`, `save_intent`, `delete`, `revision`, `build_dir`) on PostgreSQL. Store
   allocations with each revision at the same time.
4. **Move jobs to a worker.** `Jobs.start`, `_real`, `_c9s_gone` become worker tasks; stream logs
   through the database or Redis instead of memory.
5. **Rebuild the UI in React.** Behaviours to carry over, all exercised by the Playwright checks
   described in [DEVELOPMENT.md](DEVELOPMENT.md): multi-select and group drag, box select, zoom
   and pan, Connect mode with next free port, Arrange by tier, inspector for one or many devices,
   internet toggle, intent errors by field, Configs table with Ethernet segments, Lab tab with
   redeploy confirmation, Topology with tabbed and pop-out terminals, dock right/bottom with
   splitter, three themes from CSS variables.
6. **Bundle xterm.js** with the front end instead of loading it from a CDN.
