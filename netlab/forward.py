"""SSH access from outside WSL: one localhost port per device, forwarded to the device's port 22.

WSL2 passes ports bound to 127.0.0.1 inside WSL through to Windows' localhost, so
`ssh admin@localhost -p 22001` works from Windows Terminal.

c9s     kubectl port-forward deploy/<node> <port>:22  (restarted if the pod restarts)
docker  a TCP relay from 127.0.0.1:<port> to the container's management IP, port 22
"""
from __future__ import annotations

import asyncio
import json
import socket
from dataclasses import dataclass, field
from pathlib import Path

from .runtime import kubeconfig

BASE_PORT = 22000
BLOCK = 100  # ports reserved per lab


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def allocate(labs_root: Path, lab: str, nodes: list[str]) -> dict[str, int]:
    """Stable ports: each lab keeps a block of 100; each node keeps its port once given."""
    mine = labs_root / lab / "ssh.json"
    state = json.loads(mine.read_text()) if mine.exists() else {}
    ports: dict[str, int] = state.get("ports", {})
    block = state.get("block")
    if block is None:
        used = set()
        for f in labs_root.glob("*/ssh.json"):
            if f != mine:
                used.add(json.loads(f.read_text()).get("block"))
        block = next(b for b in range(0, 400) if b not in used)
    start = BASE_PORT + block * BLOCK
    for n in nodes:
        if n not in ports:
            taken = set(ports.values())
            ports[n] = next(p for p in range(start + 1, start + BLOCK) if p not in taken)
    ports = {n: p for n, p in ports.items() if n in nodes}
    state.update({"block": block, "ports": ports})
    mine.write_text(json.dumps(state, indent=1))
    return ports


async def ssh_banner(port: int, timeout: float = 3.0) -> str | None:
    """'SSH-2.0-...' when an SSH server answers on localhost:port, else None."""
    try:
        r, w = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout)
    except (OSError, asyncio.TimeoutError):
        return None
    try:
        line = await asyncio.wait_for(r.readline(), timeout)
        text = line.decode(errors="replace").strip()
        return text if text.startswith("SSH-") else None
    except (OSError, asyncio.TimeoutError):
        return None
    finally:
        w.close()


@dataclass
class Forward:
    node: str
    port: int
    target: str = ""
    state: str = "starting"  # starting | listening | failed
    detail: str = ""
    task: asyncio.Task | None = None
    server: asyncio.base_events.Server | None = None
    proc: asyncio.subprocess.Process | None = None

    def public(self) -> dict:
        return {"node": self.node, "port": self.port, "state": self.state, "detail": self.detail}


@dataclass
class LabForwards:
    lab: str
    runtime: str
    forwards: dict[str, Forward] = field(default_factory=dict)


class ForwardManager:
    def __init__(self, labs_root: Path):
        self.root = labs_root
        self.labs: dict[str, LabForwards] = {}

    def active(self, lab: str) -> LabForwards | None:
        return self.labs.get(lab)

    async def start(self, lab: str, runtime: str, nodes: list[str]) -> LabForwards:
        await self.stop(lab)
        ports = allocate(self.root, lab, nodes)
        lf = LabForwards(lab, runtime)
        self.labs[lab] = lf
        for n in nodes:
            f = Forward(n, ports[n])
            lf.forwards[n] = f
            if not port_free(f.port):
                f.state, f.detail = "failed", f"port {f.port} is in use on this machine"
                continue
            if runtime == "c9s":
                f.task = asyncio.get_running_loop().create_task(self._kubectl(lab, f))
            elif runtime == "docker":
                f.task = asyncio.get_running_loop().create_task(self._relay(lab, f))
            else:
                f.state, f.detail = "failed", "simulated runtime has no devices to reach"
        self._save(lab, enabled=True)
        return lf

    async def stop(self, lab: str, forget: bool = False) -> None:
        lf = self.labs.pop(lab, None)
        if lf:
            for f in lf.forwards.values():
                if f.task:
                    f.task.cancel()
                if f.proc and f.proc.returncode is None:
                    f.proc.terminate()
                if f.server:
                    f.server.close()
        if forget:
            self._save(lab, enabled=False)

    async def stop_all(self) -> None:
        for lab in list(self.labs):
            await self.stop(lab)

    def enabled(self, lab: str) -> bool:
        p = self.root / lab / "ssh.json"
        return p.exists() and json.loads(p.read_text()).get("enabled", False)

    def _save(self, lab: str, enabled: bool) -> None:
        p = self.root / lab / "ssh.json"
        if not p.parent.exists():
            return
        state = json.loads(p.read_text()) if p.exists() else {}
        state["enabled"] = enabled
        p.write_text(json.dumps(state, indent=1))

    async def status(self, lab: str) -> list[dict]:
        lf = self.labs.get(lab)
        if not lf:
            return []
        out = []
        for f in lf.forwards.values():
            d = f.public()
            if f.state == "listening":
                banner = await ssh_banner(f.port)
                d["ssh"] = banner
                if not banner:
                    d["detail"] = "port open, but no SSH server answered on the device"
            out.append(d)
        return out

    # ------------------------------------------------------------ workers

    async def _kubectl(self, lab: str, f: Forward) -> None:
        cmd = [
            "kubectl", "--kubeconfig", kubeconfig(), "-n", f"c9s-{lab}", "port-forward",
            "--address", "127.0.0.1", f"deploy/{f.node}", f"{f.port}:22",
        ]
        f.target = f"deploy/{f.node}:22"
        delay = 1.0
        while True:
            try:
                f.proc = await asyncio.create_subprocess_exec(
                    *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
                )
            except FileNotFoundError:
                f.state, f.detail = "failed", "kubectl not found"
                return
            assert f.proc.stdout is not None
            async for raw in f.proc.stdout:
                line = raw.decode(errors="replace").strip()
                if line.startswith("Forwarding from"):
                    f.state, f.detail, delay = "listening", "", 1.0
                elif "error" in line.lower():
                    f.detail = line[:200]
            await f.proc.wait()
            f.state = "starting"
            f.detail = f.detail or "port-forward exited; retrying"
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)

    async def _relay(self, lab: str, f: Forward) -> None:
        proc = await asyncio.create_subprocess_exec(
            "docker", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}",
            f"clab-{lab}-{f.node}", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await proc.communicate()
        ips = out.decode().split()
        if proc.returncode != 0 or not ips:
            f.state, f.detail = "failed", f"container clab-{lab}-{f.node} not found"
            return
        await self.relay(f, ips[0], 22)

    async def relay(self, f: Forward, host: str, port: int) -> None:
        """Plain TCP relay 127.0.0.1:f.port -> host:port (also used by tests)."""
        f.target = f"{host}:{port}"

        async def pipe(r: asyncio.StreamReader, w: asyncio.StreamWriter):
            try:
                while data := await r.read(65536):
                    w.write(data)
                    await w.drain()
            except (ConnectionError, OSError):
                pass
            finally:
                w.close()

        async def handle(cr: asyncio.StreamReader, cw: asyncio.StreamWriter):
            try:
                ur, uw = await asyncio.open_connection(host, port)
            except OSError:
                cw.close()
                return
            await asyncio.gather(pipe(cr, uw), pipe(ur, cw))

        f.server = await asyncio.start_server(handle, "127.0.0.1", f.port)
        f.state = "listening"
        async with f.server:
            await f.server.serve_forever()


def ssh_config(lab: str, forwards: list[dict], users: dict[str, str]) -> str:
    lines = [
        f"# netlab: lab {lab}. Append to C:\\Users\\<you>\\.ssh\\config (Windows) or ~/.ssh/config.",
        "# Lab devices are rebuilt often, so host keys are not checked.",
        "",
    ]
    for f in sorted(forwards, key=lambda x: x["port"]):
        lines += [
            f"Host {lab}-{f['node']}",
            "  HostName localhost",
            f"  Port {f['port']}",
            f"  User {users.get(f['node'], 'admin')}",
            "  StrictHostKeyChecking no",
            "  UserKnownHostsFile NUL",
            "",
        ]
    return "\n".join(lines)
