"""Deploy path with stand-in sudo/containerlab/kubectl binaries (no cluster needed)."""
from __future__ import annotations

import json
import os
import stat

import anyio
import pytest

from netlab.api.app import create_app
from test_api import Client

PODS = {"items": [
    {"metadata": {"name": "iedub02-lf01-764476598d-r2wgh"},
     "status": {"phase": "Running", "containerStatuses": [{"ready": True}, {"ready": True}]}},
    {"metadata": {"name": "iedub02-sp01-6d489b67c9-w9646"},
     "status": {"phase": "Pending", "containerStatuses": [{"ready": False}, {"ready": True}]}},
]}


def tool(dir_, name, body):
    p = dir_ / name
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def fake_bin(tmp_path, monkeypatch):
    b = tmp_path / "bin"
    b.mkdir()
    log = tmp_path / "calls.log"
    # sudo: drop -n and VAR=value words, then run the command
    tool(b, "sudo", f'''echo "sudo $*" >> {log}
while [ "$1" = "-n" ]; do shift; done
while echo "$1" | grep -q '=' ; do export "$1"; shift; done
exec "$@"
''')
    tool(b, "containerlab", f'echo "containerlab $* KUBECONFIG=$CLAB_KUBECONFIG" >> {log}; echo deploying; echo done\n')
    pods = tmp_path / "pods.json"
    pods.write_text(json.dumps(PODS))
    tool(b, "kubectl", f'cat {pods}\n')
    monkeypatch.setenv("PATH", f"{b}:{os.environ['PATH']}")
    kc = tmp_path / "kc"
    kc.write_text("apiVersion: v1\nkind: Config\n")  # deploy checks the kubeconfig exists
    monkeypatch.setenv("KUBECONFIG", str(kc))
    return log


@pytest.mark.anyio
async def test_c9s_deploy_runs_containerlab_and_reads_pods(tmp_path, fake_bin):
    client = Client(create_app(tmp_path / "home"))
    await client.post("/api/labs", {"name": "dc1", "example": "phase0"})
    st, job = await client.post(
        "/api/labs/dc1/deploy", {"runtime": "c9s", "images": {"ceos": "kind-registry:5000/ceos:4.36.3.2M"}}
    )
    assert st == 202
    for _ in range(50):
        await anyio.sleep(0.1)
        st, job = await client.get("/api/labs/dc1/job")
        if job["state"] != "running":
            break
    assert job["state"] == "succeeded", job["log"]
    calls = fake_bin.read_text()
    kc = str(tmp_path / "kc")
    assert f"sudo -n CLAB_KUBECONFIG={kc} containerlab --runtime c9s deploy -t" in calls
    assert "--reconfigure" in calls and f"KUBECONFIG={kc}" in calls

    topo = (tmp_path / "home" / "labs" / "dc1" / "build" / "dc1.clab.yml").read_text()
    assert "image: kind-registry:5000/ceos:4.36.3.2M" in topo

    st, s = await client.get("/api/labs/dc1/status")
    assert s["nodes"]["iedub02-lf01"]["state"] == "running"
    assert s["nodes"]["iedub02-sp01"] == {"state": "starting", "detail": "Pending, 1/2 ready"}
    assert s["nodes"]["h1"]["state"] == "stopped"
    assert "--label clab-node-name=h1 --cmd 'ip -br addr'" in s["exec"]["h1"]


@pytest.mark.anyio
async def test_password_prompt_explained(tmp_path, fake_bin):
    tool(fake_bin.parent / "bin", "sudo", 'echo "sudo: a password is required" >&2; exit 1\n')
    client = Client(create_app(tmp_path / "home"))
    await client.post("/api/labs", {"name": "dc1", "example": "phase0"})
    await client.post("/api/labs/dc1/deploy", {"runtime": "docker"})
    for _ in range(50):
        await anyio.sleep(0.1)
        st, job = await client.get("/api/labs/dc1/job")
        if job["state"] != "running":
            break
    assert job["state"] == "failed"
    assert any("NOPASSWD:SETENV" in line for line in job["log"])
