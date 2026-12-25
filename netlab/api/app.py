"""HTTP API + static web UI (Starlette)."""
from __future__ import annotations

import asyncio
import getpass
import itertools
import json
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml
from pydantic import ValidationError
import contextlib

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from ..engine import EngineError, Result, natural, resolve
from ..lint import lint
from ..models import Design
from ..platforms import PLATFORMS
from ..roles import catalogue as role_catalogue
from ..ansible import inventory as ansible_inventory
from ..render import clab_topology, render_configs, write_bare, write_lab
from ..runtime import clab_command, exec_hint, kubeconfig, node_status
from ..forward import ForwardManager, ssh_config
from ..store import Store, StoreError
from ..terminal import PtySession, TerminalError, terminal_argv

STATIC = Path(__file__).parent / "static"


class UIFiles(StaticFiles):
    """The web UI's files, rechecked by the browser on every load (a cheap 304 when unchanged),
    so an updated netlab never runs against JavaScript cached from an older version."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response
RUNTIMES = ("docker", "c9s", "fake")


# ---------------------------------------------------------------- jobs


@dataclass
class Job:
    id: int
    lab: str
    verb: str
    runtime: str
    state: str = "running"  # running | succeeded | failed
    rc: int | None = None
    started: float = field(default_factory=time.time)
    finished: float | None = None
    log: list[str] = field(default_factory=list)

    def public(self) -> dict:
        return asdict(self)


class Jobs:
    def __init__(self):
        self._ids = itertools.count(1)
        self.latest: dict[str, Job] = {}
        self.fake_state: dict[str, dict] = {}

    def running(self, lab: str) -> bool:
        j = self.latest.get(lab)
        return bool(j and j.state == "running")

    def start(self, lab: str, verb: str, runtime: str, topo: Path, nodes: list[str]) -> Job:
        job = Job(id=next(self._ids), lab=lab, verb=verb, runtime=runtime)
        self.latest[lab] = job
        if runtime == "fake":
            asyncio.get_running_loop().create_task(self._fake(job, nodes))
        else:
            asyncio.get_running_loop().create_task(self._real(job, topo))
        return job

    async def _real(self, job: Job, topo: Path) -> None:
        cmd = clab_command(job.runtime, job.verb, topo, non_interactive=True)
        job.log.append("+ " + " ".join(cmd))
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, cwd=topo.parent,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            )
            assert proc.stdout is not None
            async for raw in proc.stdout:
                job.log.append(raw.decode(errors="replace").rstrip())
            job.rc = await proc.wait()
        except FileNotFoundError as e:
            job.log.append(str(e))
            job.rc = 127
        if job.rc == 0 and job.verb == "destroy" and job.runtime == "c9s":
            if not await self._c9s_gone(job):
                job.rc = 1
        if job.rc != 0 and any("a password is required" in l for l in job.log):
            job.log.append(
                "netlab needs passwordless sudo for containerlab. Add with 'sudo visudo -f "
                "/etc/sudoers.d/netlab':  <you> ALL=(root) NOPASSWD:SETENV: /usr/bin/containerlab"
            )
        job.state = "succeeded" if job.rc == 0 else "failed"
        job.finished = time.time()

    async def _kubectl(self, *args: str) -> tuple[int, str]:
        try:
            p = await asyncio.create_subprocess_exec(
                "kubectl", "--kubeconfig", kubeconfig(), *args,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            )
        except FileNotFoundError:
            return 127, "kubectl not found"
        out, _ = await p.communicate()
        return p.returncode or 0, out.decode(errors="replace").strip()

    async def _c9s_gone(self, job: Job, wait: float = 120, settle: float = 10, step: float = 2) -> bool:
        """After containerlab destroy: make sure nothing is left that Clabernetes could rebuild."""
        ns = f"c9s-{job.lab}"
        kinds = "topologies.c9s.run,nodes.c9s.run,links.c9s.run,deployments,pods"
        job.log.append(f"[netlab] checking that namespace {ns} is gone")
        cleaned = False
        waited = 0.0
        while waited <= wait:
            rc, out = await self._kubectl("get", "namespace", ns, "-o", "name")
            if rc != 0 and ("NotFound" in out or "not found" in out):
                job.log.append(f"[netlab] {ns} is gone; the lab is destroyed")
                return True
            if rc == 127:
                job.log.append("[netlab] kubectl not found; cannot confirm the lab is gone")
                return False
            if waited >= settle and not cleaned:
                _, left = await self._kubectl("-n", ns, "get", kinds, "--no-headers", "-o", "name")
                job.log.append(f"[netlab] {ns} still exists after {int(waited)}s. Left behind:")
                job.log += [f"    {l}" for l in left.splitlines()] or ["    (nothing listed)"]
                job.log.append("[netlab] removing the Topology first so Clabernetes stops rebuilding devices")
                for kind in ("topologies.c9s.run", "nodes.c9s.run", "links.c9s.run"):
                    _, o = await self._kubectl("-n", ns, "delete", kind, "--all", "--wait=false")
                    if o:
                        job.log.append(f"    {o.splitlines()[0]}" + (" ..." if len(o.splitlines()) > 1 else ""))
                _, o = await self._kubectl("delete", "namespace", ns, "--wait=false")
                job.log.append(f"    {o or 'namespace delete requested'}")
                cleaned = True
            await asyncio.sleep(step)
            waited += step
        _, left = await self._kubectl("-n", ns, "get", kinds, "--no-headers", "-o", "name")
        job.log.append(f"[netlab] {ns} is still there after {int(wait)}s. Still present:")
        job.log += [f"    {l}" for l in left.splitlines()] or ["    (nothing listed)"]
        job.log.append(f"[netlab] check with: kubectl -n {ns} get {kinds}")
        return False

    async def _fake(self, job: Job, nodes: list[str]) -> None:
        state = self.fake_state.setdefault(job.lab, {})
        job.log.append(f"[fake] {job.verb} {job.lab}: {len(nodes)} nodes")
        if job.verb == "deploy":
            for n in nodes:
                state[n] = {"state": "starting", "detail": "fake pod starting"}
            for n in nodes:
                await asyncio.sleep(0.3)
                state[n] = {"state": "running", "detail": "fake pod ready"}
                job.log.append(f"[fake] {n} running")
        else:
            for n in nodes:
                await asyncio.sleep(0.1)
                state.pop(n, None)
                job.log.append(f"[fake] {n} removed")
        job.rc, job.state, job.finished = 0, "succeeded", time.time()


# ---------------------------------------------------------------- helpers


def err(status: int, message: str, details: list | None = None) -> JSONResponse:
    return JSONResponse({"error": message, "details": details or []}, status_code=status)


def validation_details(e: ValidationError) -> list[dict]:
    return [
        {"loc": ".".join(str(x) for x in d.get("loc", ())), "msg": d.get("msg", "")}
        for d in e.errors()
    ]


def build(store: Store, lab: str) -> Result:
    design, intent = store.load(lab)
    return resolve(design, intent)


def handle(fn):
    async def wrapper(request: Request):
        try:
            return await fn(request)
        except KeyError as e:
            return err(404, f"lab {e.args[0]!r} not found")
        except ValidationError as e:
            return err(422, "invalid input", validation_details(e))
        except yaml.YAMLError as e:
            return err(422, f"YAML error: {e}")
        except (EngineError, StoreError) as e:
            return err(400, str(e))
    return wrapper


def _meta_path(store: Store, lab: str) -> Path:
    return store.lab_dir(lab) / "build" / "deployed.json"


def _deployed(store: Store, lab: str) -> dict | None:
    p = _meta_path(store, lab)
    return json.loads(p.read_text()) if p.exists() else None


# ---------------------------------------------------------------- app


def create_app(home: Path | None = None, fake_runtime: bool = False) -> Starlette:
    store = Store(home)
    jobs = Jobs()
    forwards = ForwardManager(store.root)

    def device_users(design) -> dict[str, str]:
        return {n: "admin" for n in design.nodes}  # cEOS and netlab-host both use admin

    @handle
    async def system(request: Request):
        sudo_ok = False
        if shutil.which("sudo") and shutil.which("containerlab") and not fake_runtime:
            p = await asyncio.create_subprocess_exec(
                "sudo", "-n", "-l", shutil.which("containerlab"),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            sudo_ok = (await p.wait()) == 0
        return JSONResponse({
            "fake_runtime": fake_runtime,
            "user": getpass.getuser(),
            "runtimes": ["fake"] if fake_runtime else ["c9s", "docker"],
            "tools": {t: shutil.which(t) for t in ("containerlab", "kubectl", "docker")},
            "sudo_ok": sudo_ok or fake_runtime,
            "examples": store.examples(),
        })

    @handle
    async def platforms(request: Request):
        return JSONResponse({
            k: {"kind": p.clab_kind, "image": p.default_image, "switch": p.is_switch, "vm": p.vm,
                "iface_pattern": p.iface_pattern, "rendered": p.templates is not None or not p.is_switch}
            for k, p in PLATFORMS.items()
        })

    @handle
    async def roles(request: Request):
        return JSONResponse(role_catalogue())

    @handle
    async def labs(request: Request):
        if request.method == "GET":
            return JSONResponse(store.list())
        body = await request.json()
        return JSONResponse(store.create(body.get("name", ""), body.get("example")), status_code=201)

    @handle
    async def lab(request: Request):
        name = request.path_params["lab"]
        if request.method == "DELETE":
            store.read(name)  # 404 for a lab that does not exist
            if jobs.running(name):
                return err(409, "a job is running for this lab: wait for it to finish")
            if _deployed(store, name):
                # deleting the files would leave its devices running with nothing in netlab to destroy them
                return err(409, f"lab {name} is deployed: destroy it on the Lab tab first")
            await forwards.stop(name, forget=True)
            store.delete(name)
            return JSONResponse({"deleted": name})
        data = store.read(name)
        data["design"] = Design.model_validate(yaml.safe_load(data["design_yaml"])).model_dump(mode="json")
        data["deployed"] = _deployed(store, name)
        return JSONResponse(data)

    @handle
    async def design(request: Request):
        name = request.path_params["lab"]
        d = Design.model_validate(await request.json())
        return JSONResponse({"revision": store.save_design(name, d)})

    @handle
    async def intent(request: Request):
        name = request.path_params["lab"]
        text = (await request.body()).decode()
        return JSONResponse({"revision": store.save_intent(name, text)})

    def summary(s) -> dict:
        if getattr(s, "template", "main") == "campus":
            return {"role": s.role, "loopback": str(s.loopback) if s.loopback else "",
                    "bgp_asn": s.bgp_asn or "",
                    "links": [f"{r.name} {r.ip}{' OSPF' if r.ospf else ''}" for r in s.routed]
                    + [f"Po{l.id} {l.description}" for l in s.lags]
                    + [f"Vlan{v.id} {v.ip} (gateway {v.vip})" for v in s.vlans if v.ip]}
        if getattr(s, "template", "main") == "branch":
            return {"role": s.role, "side": s.side, "vrrp_priority": s.vrrp_priority,
                    "stp_priority": s.stp_priority,
                    "gateways": [f"Vlan{v.id} {v.ip} (VRRP {v.vip})" for v in s.vlans if v.ip]}
        return {"asn": s.asn, "loopback": str(s.loopback), "vtep": str(s.vtep) if s.vtep else None,
                "role": s.role, "segments": [f"Po{p.id} {p.description} {p.esi}" for p in s.port_channels]}

    @handle
    async def render(request: Request):
        name = request.path_params["lab"]
        result = build(store, name)
        problems = lint(result)
        return JSONResponse({
            "ok": not problems,
            "lint": problems,
            "allocations": result.allocations.as_dict(),
            "configs": render_configs(result),
            "topology": yaml.safe_dump(clab_topology(result), sort_keys=False, width=120),
            "kind": "branch" if result.intent.spec.branch is not None
                    else "campus" if result.intent.spec.campus is not None else "fabric",
            "switches": {n: summary(s) for n, s in result.switches.items()},
        })

    @handle
    async def action(request: Request):
        name = request.path_params["lab"]
        verb = request.path_params["verb"]
        if verb not in ("deploy", "destroy"):
            return err(404, f"unknown action {verb!r}")
        body = await request.json() if (await request.body()) else {}
        runtime = "fake" if fake_runtime else body.get("runtime", "c9s")
        if runtime not in RUNTIMES:
            return err(400, f"unknown runtime {runtime!r}")
        if jobs.running(name):
            return err(409, "a job is already running for this lab")
        if runtime == "c9s" and not Path(kubeconfig()).is_file():
            return err(400, f"no Kubernetes config at {kubeconfig()}: the kind cluster is not set up for "
                            "this user. Run 'bash scripts/c9s-cluster.sh' as your normal user (or, if the "
                            "cluster exists, 'kind export kubeconfig --name c9s'), then deploy again.")
        images = {k: v for k, v in (body.get("images") or {}).items() if v}
        config = body.get("config", "intent")
        if config not in ("intent", "bare"):
            return err(400, f"unknown config mode {config!r}: use intent or bare")
        if verb == "deploy":
            out = store.lab_dir(name) / "build"
            if config == "bare":
                # management and SSH only: the design alone decides, the intent is not used
                design_only = store.load_design(name)
                nodes = sorted(design_only.nodes, key=natural)
                if out.exists():
                    shutil.rmtree(out)
                topo = write_bare(design_only, out, images)
            else:
                result = build(store, name)
                problems = lint(result)
                if problems:
                    return err(400, "lint failed; fix before deploying", problems)
                nodes = sorted(result.design.nodes, key=natural)
                if out.exists():
                    shutil.rmtree(out)
                topo = write_lab(result, out, images)
            _meta_path(store, name).write_text(json.dumps(
                {"runtime": runtime, "images": images, "revision": store.revision(name),
                 "topology": str(topo), "config": config, "at": time.time()}
            ))
        else:
            meta = _deployed(store, name)
            if not meta:
                return err(400, "lab is not deployed")
            runtime, topo = meta["runtime"], Path(meta["topology"])
            nodes = sorted(store.load_design(name).nodes, key=natural)
            await forwards.stop(name)  # no port-forwards retrying against devices being removed
        job = jobs.start(name, verb, runtime, topo, nodes)
        if verb == "deploy" and forwards.enabled(name):
            async def resume():
                while job.state == "running":
                    await asyncio.sleep(0.5)
                if job.state == "succeeded":
                    await forwards.start(name, runtime, nodes)
            asyncio.get_running_loop().create_task(resume())
        if verb == "destroy":
            async def forget():
                while job.state == "running":
                    await asyncio.sleep(0.2)
                if job.state == "succeeded":
                    _meta_path(store, name).unlink(missing_ok=True)
                    await forwards.stop(name)
            asyncio.get_running_loop().create_task(forget())
        return JSONResponse(job.public(), status_code=202)

    @handle
    async def job(request: Request):
        name = request.path_params["lab"]
        store.read(name)
        j = jobs.latest.get(name)
        return JSONResponse(j.public() if j else None)

    @handle
    async def status(request: Request):
        name = request.path_params["lab"]
        design, _ = store.load(name)
        meta = _deployed(store, name)
        nodes = sorted(design.nodes)
        if not meta:
            return JSONResponse({"deployed": None, "nodes": {n: {"state": "stopped", "detail": ""} for n in nodes}})
        st = await node_status(meta["runtime"], name, nodes, jobs.fake_state.get(name))
        topo = Path(meta["topology"])
        hints = {
            n: exec_hint(meta["runtime"], name, n, topo, PLATFORMS[design.nodes[n].platform].is_switch)
            for n in nodes
        }
        return JSONResponse({"deployed": meta, "nodes": st, "exec": hints})

    @handle
    async def ssh(request: Request):
        name = request.path_params["lab"]
        design, _ = store.load(name)
        if request.method == "POST":
            body = await request.json() if (await request.body()) else {}
            if body.get("enabled"):
                meta = _deployed(store, name)
                if not meta:
                    return err(400, "deploy the lab before turning on SSH access")
                await forwards.start(name, meta["runtime"], sorted(design.nodes, key=natural))
                await asyncio.sleep(1.0)  # let port-forwards come up before reporting
            else:
                await forwards.stop(name, forget=True)
        items = await forwards.status(name)
        users = device_users(design)
        for it in items:
            it["user"] = users.get(it["node"], "admin")
            it["command"] = f"ssh {it['user']}@localhost -p {it['port']}"
            it["alias"] = f"{name}-{it['node']}"
        return JSONResponse({"enabled": forwards.active(name) is not None, "forwards": items})

    @handle
    async def ssh_cfg(request: Request):
        name = request.path_params["lab"]
        design, _ = store.load(name)
        items = await forwards.status(name)
        text = ssh_config(name, items, device_users(design))
        if request.query_params.get("os") == "linux":
            text = text.replace("UserKnownHostsFile NUL", "UserKnownHostsFile /dev/null")
        return PlainTextResponse(
            text, headers={"content-disposition": f'attachment; filename="netlab-{name}.sshconfig"'}
        )

    @handle
    async def ansible_inv(request: Request):
        name = request.path_params["lab"]
        design = store.load_design(name)
        lf = forwards.active(name)
        if not lf:
            return err(400, "turn on SSH access first: the inventory points at each device's SSH port")
        ports = {f.node: f.port for f in lf.forwards.values()}
        return PlainTextResponse(
            ansible_inventory(design, ports),
            headers={"content-disposition": f'attachment; filename="{name}-inventory.yml"'},
        )

    async def terminal(ws: WebSocket):
        name, node = ws.path_params["lab"], ws.path_params["node"]
        await ws.accept()

        async def fail(msg: str):
            await ws.send_bytes(f"\r\n\x1b[31m{msg}\x1b[0m\r\n".encode())
            await ws.close(code=4000)

        try:
            design, _ = store.load(name)
        except (KeyError, StoreError, ValidationError):
            return await fail(f"lab {name} not found")
        if node not in design.nodes:
            return await fail(f"{node} is not in lab {name}")
        meta = _deployed(store, name)
        if not meta:
            return await fail("the lab is not deployed")
        plat = PLATFORMS[design.nodes[node].platform]
        if plat.vm and meta["runtime"] != "fake":
            return await fail(f"{node} runs {plat.name} as a VM: open it over SSH (Lab tab, SSH access, "
                              "login admin/admin), then 'show interfaces status' or 'vtysh'")
        is_switch = plat.is_switch
        try:
            argv = await terminal_argv(meta["runtime"], name, node, is_switch)
        except TerminalError as e:
            return await fail(str(e))
        cols = int(ws.query_params.get("cols", 120))
        rows = int(ws.query_params.get("rows", 32))
        session = PtySession(argv, cols, rows)

        async def pump_out():
            while (data := await session.queue.get()) is not None:
                await ws.send_bytes(data)
            await ws.send_bytes(b"\r\n\x1b[2m[session ended]\x1b[0m\r\n")
            await ws.close()

        out_task = asyncio.get_running_loop().create_task(pump_out())
        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                if msg.get("bytes"):
                    session.write(msg["bytes"])
                elif msg.get("text"):
                    m = json.loads(msg["text"])
                    if m.get("t") == "in":
                        session.write(m.get("d", "").encode())
                    elif m.get("t") == "resize":
                        session.resize(m.get("cols", 120), m.get("rows", 32))
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            out_task.cancel()
            session.close()

    @contextlib.asynccontextmanager
    async def lifespan(app):
        # resume SSH access for labs that had it on and are still deployed
        for item in store.list():
            meta = _deployed(store, item["name"])
            if meta and forwards.enabled(item["name"]):
                try:
                    design, _ = store.load(item["name"])
                    await forwards.start(item["name"], meta["runtime"], sorted(design.nodes, key=natural))
                except Exception:
                    pass
        yield
        await forwards.stop_all()

    routes = [
        Route("/api/system", system),
        Route("/api/platforms", platforms),
        Route("/api/roles", roles),
        Route("/api/labs", labs, methods=["GET", "POST"]),
        Route("/api/labs/{lab}", lab, methods=["GET", "DELETE"]),
        Route("/api/labs/{lab}/design", design, methods=["PUT"]),
        Route("/api/labs/{lab}/intent", intent, methods=["PUT"]),
        Route("/api/labs/{lab}/render", render, methods=["POST"]),
        Route("/api/labs/{lab}/job", job),
        Route("/api/labs/{lab}/status", status),
        Route("/api/labs/{lab}/ssh", ssh, methods=["GET", "POST"]),
        Route("/api/labs/{lab}/ssh/config", ssh_cfg),
        Route("/api/labs/{lab}/ansible/inventory", ansible_inv),
        WebSocketRoute("/api/labs/{lab}/nodes/{node}/terminal", terminal),
        Route("/api/labs/{lab}/{verb}", action, methods=["POST"]),
        Mount("/", UIFiles(directory=STATIC, html=True)),
    ]
    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.forwards = forwards
    return app


def serve(host: str, port: int, home: Path | None, fake_runtime: bool) -> None:
    import uvicorn

    mode = " (fake runtime: deploys are simulated)" if fake_runtime else ""
    print(f"netlab UI on http://{host}:{port}{mode}")
    uvicorn.run(create_app(home, fake_runtime), host=host, port=port, log_level="warning")
