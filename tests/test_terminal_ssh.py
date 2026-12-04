"""Terminal WebSocket (PTY bridge) and SSH forwarding, without a cluster."""
from __future__ import annotations

import asyncio
import json
import os
import stat

import anyio
import pytest

from netlab.api.app import create_app
from netlab.forward import Forward, ForwardManager, allocate, ssh_banner, ssh_config
from test_api import Client


@pytest.fixture
def anyio_backend():
    return "asyncio"


class WS:
    """Drive an ASGI websocket endpoint in-process."""

    def __init__(self, app, path, query=b"cols=100&rows=30"):
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.outbox: asyncio.Queue = asyncio.Queue()
        scope = {"type": "websocket", "asgi": {"version": "3.0"}, "path": path, "raw_path": path.encode(),
                 "query_string": query, "root_path": "", "headers": [], "subprotocols": [],
                 "client": ("t", 1), "server": ("t", 80), "scheme": "ws"}
        self.inbox.put_nowait({"type": "websocket.connect"})
        self.task = asyncio.get_running_loop().create_task(app(scope, self.inbox.get, self.outbox.put))

    async def read_until(self, needle: bytes, timeout=5.0) -> bytes:
        buf = b""
        end = asyncio.get_running_loop().time() + timeout
        while needle not in buf:
            left = end - asyncio.get_running_loop().time()
            if left <= 0:
                raise AssertionError(f"{needle!r} not seen in {buf[-400:]!r}")
            msg = await asyncio.wait_for(self.outbox.get(), left)
            if msg["type"] == "websocket.send":
                buf += msg.get("bytes") or (msg.get("text") or "").encode()
            elif msg["type"] == "websocket.close":
                buf += b"<closed>"
                if needle != b"<closed>":
                    raise AssertionError(f"closed before {needle!r}: {buf[-400:]!r}")
        return buf

    def send(self, obj):
        self.inbox.put_nowait({"type": "websocket.receive", "text": json.dumps(obj)})

    async def disconnect(self):
        self.inbox.put_nowait({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(self.task, 5)


async def deployed_fake(tmp_path):
    app = create_app(tmp_path, fake_runtime=True)
    c = Client(app)
    await c.post("/api/labs", {"name": "dc1", "example": "phase0"})
    await c.post("/api/labs/dc1/deploy", {})
    for _ in range(60):
        await anyio.sleep(0.1)
        st, job = await c.get("/api/labs/dc1/job")
        if job["state"] != "running":
            break
    return app, c


@pytest.mark.anyio
async def test_terminal_runs_shell_in_pty_and_resizes(tmp_path):
    app, _ = await deployed_fake(tmp_path)
    ws = WS(app, "/api/labs/dc1/nodes/iedub02-lf01/terminal")
    await ws.read_until(b"iedub02-lf01# ")
    ws.send({"t": "in", "d": "stty size; tty; echo marker-$((6*7))\n"})
    out = await ws.read_until(b"marker-42")
    assert b"30 100" in out and b"/dev/pts/" in out
    ws.send({"t": "resize", "cols": 140, "rows": 40})
    ws.send({"t": "in", "d": "stty size\n"})
    await ws.read_until(b"40 140")
    ws.send({"t": "in", "d": "exit\n"})
    await ws.read_until(b"[session ended]")
    await ws.disconnect()


@pytest.mark.anyio
async def test_terminal_refuses_unknown_node_and_undeployed_lab(tmp_path):
    app, c = await deployed_fake(tmp_path)
    ws = WS(app, "/api/labs/dc1/nodes/nope/terminal")
    out = await ws.read_until(b"<closed>")
    assert b"nope is not in lab dc1" in out
    await c.post("/api/labs", {"name": "idle", "example": "phase0"})
    ws = WS(app, "/api/labs/idle/nodes/iedub02-lf01/terminal")
    assert b"not deployed" in await ws.read_until(b"<closed>")


def test_port_allocation_is_stable_and_separate_per_lab(tmp_path):
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir()
    pa = allocate(tmp_path, "a", ["iedub02-sp01", "iedub02-lf01", "h1"])
    pb = allocate(tmp_path, "b", ["iedub02-lf01"])
    assert pa == {"iedub02-sp01": 22001, "iedub02-lf01": 22002, "h1": 22003}
    assert pb == {"iedub02-lf01": 22101}
    again = allocate(tmp_path, "a", ["h1", "iedub02-lf01", "leaf9", "iedub02-sp01"])
    assert again == {"iedub02-sp01": 22001, "iedub02-lf01": 22002, "h1": 22003, "leaf9": 22004}


@pytest.mark.anyio
async def test_relay_reaches_ssh_server_and_banner_detected(tmp_path):
    async def fake_sshd(r, w):
        w.write(b"SSH-2.0-OpenSSH_9.6 netlab-test\r\n")
        await w.drain()
        w.close()
    server = await asyncio.start_server(fake_sshd, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    f = Forward("iedub02-lf01", 0)
    with __import__("socket").socket() as s:
        s.bind(("127.0.0.1", 0)); f.port = s.getsockname()[1]
    task = asyncio.get_running_loop().create_task(ForwardManager(tmp_path).relay(f, "127.0.0.1", port))
    for _ in range(50):
        await asyncio.sleep(0.02)
        if f.state == "listening":
            break
    assert await ssh_banner(f.port) == "SSH-2.0-OpenSSH_9.6 netlab-test"
    task.cancel(); server.close()


@pytest.mark.anyio
async def test_c9s_ssh_uses_kubectl_port_forward(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"; bindir.mkdir()
    log = tmp_path / "kubectl.log"
    k = bindir / "kubectl"
    k.write_text(f'#!/bin/sh\necho "$*" >> {log}\necho "Forwarding from 127.0.0.1:x -> 22"\nsleep 30\n')
    k.chmod(k.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    mgr = ForwardManager(tmp_path)
    (tmp_path / "dc1").mkdir()
    lf = await mgr.start("dc1", "c9s", ["iedub02-lf01", "iedub02-sp01"])
    for _ in range(50):
        await asyncio.sleep(0.05)
        if all(f.state == "listening" for f in lf.forwards.values()):
            break
    assert {f.state for f in lf.forwards.values()} == {"listening"}
    calls = log.read_text()
    assert "-n c9s-dc1 port-forward --address 127.0.0.1 deploy/iedub02-lf01 22001:22" in calls
    assert mgr.enabled("dc1")
    await mgr.stop("dc1", forget=True)
    assert not mgr.enabled("dc1")


def test_ssh_config_text():
    text = ssh_config("dc1", [{"node": "iedub02-lf01", "port": 22002}, {"node": "iedub02-sp01", "port": 22001}], {"iedub02-lf01": "admin"})
    assert "Host dc1-iedub02-sp01\n  HostName localhost\n  Port 22001\n  User admin" in text
    assert text.index("dc1-iedub02-sp01") < text.index("dc1-iedub02-lf01")


@pytest.mark.anyio
async def test_ssh_api_requires_deploy_and_reports_fake(tmp_path):
    app = create_app(tmp_path, fake_runtime=True)
    c = Client(app)
    await c.post("/api/labs", {"name": "dc1", "example": "phase0"})
    st, r = await c.post("/api/labs/dc1/ssh", {"enabled": True})
    assert st == 400 and "deploy the lab" in r["error"]
    app2, c2 = await deployed_fake(tmp_path / "x")
    st, r = await c2.post("/api/labs/dc1/ssh", {"enabled": True})
    assert st == 200 and r["enabled"]
    assert {f["state"] for f in r["forwards"]} == {"failed"}  # simulated runtime: nothing to reach
    assert r["forwards"][0]["command"].startswith("ssh admin@localhost -p 220")
    st, r = await c2.post("/api/labs/dc1/ssh", {"enabled": False})
    assert r == {"enabled": False, "forwards": []}
