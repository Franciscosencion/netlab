from __future__ import annotations

import json

import anyio
import pytest
import yaml

from netlab.api.app import create_app


@pytest.fixture
def anyio_backend():
    return "asyncio"


class Client:
    """Minimal in-process ASGI client (no httpx needed)."""

    def __init__(self, app):
        self.app = app

    async def request(self, method: str, path: str, body=None, raw: bytes | None = None):
        payload = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
        headers = [(b"content-type", b"application/json")] if raw is None and body is not None else []
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
            "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
            "root_path": "", "headers": headers, "client": ("test", 1), "server": ("test", 80),
        }
        sent = False
        out = {"status": None, "body": b""}

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": payload, "more_body": False}
            await anyio.sleep(3600)

        async def send(msg):
            if msg["type"] == "http.response.start":
                out["status"] = msg["status"]
            elif msg["type"] == "http.response.body":
                out["body"] += msg.get("body", b"")

        await self.app(scope, receive, send)
        ctype_json = out["body"][:1] in (b"{", b"[") or out["body"] in (b"null",)
        return out["status"], (json.loads(out["body"]) if ctype_json else out["body"].decode())

    get = lambda self, p: self.request("GET", p)
    post = lambda self, p, b=None: self.request("POST", p, b)
    put = lambda self, p, b=None, raw=None: self.request("PUT", p, b, raw)
    delete = lambda self, p: self.request("DELETE", p)


@pytest.fixture
def client(tmp_path):
    return Client(create_app(tmp_path, fake_runtime=True))


@pytest.mark.anyio
async def test_create_from_example_and_render(client):
    st, lab = await client.post("/api/labs", {"name": "dc1", "example": "evpn1"})
    assert st == 201 and lab["revision"] == 1
    st, labs = await client.get("/api/labs")
    assert labs == [{"name": "dc1", "revision": 1}]
    st, r = await client.post("/api/labs/dc1/render")
    assert st == 200 and r["ok"] and r["lint"] == []
    assert "vxlan vlan 10 vni 10010" in r["configs"]["iedub02-lf01"]
    assert r["allocations"]["vteps"]["iedub02-lf02"] == "10.0.1.4/32"


@pytest.mark.anyio
async def test_design_save_roundtrip_and_validation(client):
    await client.post("/api/labs", {"name": "dc1", "example": "evpn1"})
    st, lab = await client.get("/api/labs/dc1")
    design = lab["design"]
    design["nodes"]["iedub02-lf01"]["ui"] = {"x": 120, "y": 300}
    st, res = await client.put("/api/labs/dc1/design", design)
    assert st == 200 and res["revision"] == 2
    st, lab = await client.get("/api/labs/dc1")
    assert lab["design"]["nodes"]["iedub02-lf01"]["ui"] == {"x": 120, "y": 300}
    assert "- - iedub02-sp01:eth1" in lab["design_yaml"]  # links stored in short form

    design["links"].append({"a": {"node": "iedub02-sp01", "iface": "eth1"}, "b": {"node": "iedub02-lf02", "iface": "eth9"}})
    st, res = await client.put("/api/labs/dc1/design", design)
    assert st == 422 and "more than one link" in res["details"][0]["msg"]


@pytest.mark.anyio
async def test_intent_errors_are_reported(client):
    await client.post("/api/labs", {"name": "dc1", "example": "evpn1"})
    st, lab = await client.get("/api/labs/dc1")
    bad = lab["intent_yaml"].replace("l2vni: 10020", "l2vni: 10010")
    st, res = await client.put("/api/labs/dc1/intent", raw=bad.encode())
    assert st == 422 and "duplicate VNI" in res["details"][0]["msg"]
    st, res = await client.put("/api/labs/dc1/intent", raw=b"spec: [unclosed")
    assert st == 422 and "YAML" in res["error"]


@pytest.mark.anyio
async def test_engine_error_is_400(client):
    await client.post("/api/labs", {"name": "dc1", "example": "evpn1"})
    st, lab = await client.get("/api/labs/dc1")
    design = lab["design"]
    design["nodes"]["border1"] = {"platform": "ceos", "role": "border"}
    design["naming"] = "free"
    await client.put("/api/labs/dc1/design", design)
    st, res = await client.post("/api/labs/dc1/render")
    assert st == 400 and "role 'border'" in res["error"]


@pytest.mark.anyio
async def test_fake_deploy_status_destroy(client):
    await client.post("/api/labs", {"name": "dc1", "example": "phase0"})
    st, s = await client.get("/api/labs/dc1/status")
    assert s["deployed"] is None
    st, job = await client.post("/api/labs/dc1/deploy", {"runtime": "c9s"})
    assert st == 202 and job["runtime"] == "fake"
    st, again = await client.post("/api/labs/dc1/deploy", {})
    assert st == 409
    for _ in range(50):
        await anyio.sleep(0.1)
        st, job = await client.get("/api/labs/dc1/job")
        if job["state"] != "running":
            break
    assert job["state"] == "succeeded"
    st, s = await client.get("/api/labs/dc1/status")
    assert s["deployed"]["runtime"] == "fake"
    assert {v["state"] for v in s["nodes"].values()} == {"running"}
    st, job = await client.post("/api/labs/dc1/destroy")
    for _ in range(50):
        await anyio.sleep(0.1)
        st, job = await client.get("/api/labs/dc1/job")
        if job["state"] != "running":
            break
    await anyio.sleep(0.3)
    st, s = await client.get("/api/labs/dc1/status")
    assert s["deployed"] is None


@pytest.mark.anyio
async def test_not_found_and_bad_names(client):
    st, res = await client.get("/api/labs/nope")
    assert st == 404
    st, res = await client.post("/api/labs", {"name": "Bad Name"})
    assert st == 400
    st, res = await client.post("/api/labs", {"name": "blank"})
    assert st == 201
    st, r = await client.post("/api/labs/blank/render")
    assert st == 200 and r["configs"] == {}


@pytest.mark.anyio
async def test_platforms_and_system(client):
    st, p = await client.get("/api/platforms")
    assert p["ceos"]["kind"] == "arista_ceos" and p["xrd"]["rendered"] is False
    st, s = await client.get("/api/system")
    assert s["fake_runtime"] and "evpn1" in s["examples"]


@pytest.mark.anyio
async def test_branch_example_renders_and_deploys(client, tmp_path):
    await client.post("/api/labs", {"name": "ieork01", "example": "branch-ieork01"})
    st, r = await client.post("/api/labs/ieork01/render")
    assert st == 200 and r["ok"] and r["lint"] == []
    assert "vrrp 1 ipv4 10.64.16.1" in r["configs"]["ieork01-wr01"]
    assert "switchport mode trunk phone" in r["configs"]["ieork01-as02"]
    st, job = await client.post("/api/labs/ieork01/deploy", {"runtime": "fake", "config": "intent"})
    assert st == 202
    for _ in range(50):
        await anyio.sleep(0.1)
        st, job = await client.get("/api/labs/ieork01/job")
        if job["state"] != "running":
            break
    assert job["state"] == "succeeded", job
    cfgs = list(tmp_path.rglob("ieork01-wr02.cfg"))
    assert cfgs and "vrrp 1 priority-level 100" in cfgs[0].read_text()


@pytest.mark.anyio
async def test_campus_example_renders(client):
    await client.post("/api/labs", {"name": "iedub01", "example": "campus-iedub01"})
    st, r = await client.post("/api/labs/iedub01/render")
    assert st == 200 and r["ok"] and r["kind"] == "campus"
    assert r["switches"]["iedub01-wr01"]["bgp_asn"] == 65101
    assert "Po1000 MLAG peer-link" in r["switches"]["iedub01-cs01"]["links"]



@pytest.mark.anyio
async def test_delete_lab(client):
    await client.post("/api/labs", {"name": "gone", "example": "phase0"})
    st, r = await client.delete("/api/labs/gone")
    assert st == 200 and r["deleted"] == "gone"
    st, labs = await client.get("/api/labs")
    assert "gone" not in [l["name"] for l in labs]
    st, _ = await client.delete("/api/labs/gone")
    assert st == 404


@pytest.mark.anyio
async def test_deployed_lab_cannot_be_deleted(client):
    await client.post("/api/labs", {"name": "busy", "example": "phase0"})
    st, _ = await client.post("/api/labs/busy/deploy", {"runtime": "fake", "config": "intent"})
    assert st == 202
    for _ in range(50):
        await anyio.sleep(0.1)
        st, job = await client.get("/api/labs/busy/job")
        if job["state"] != "running":
            break
    st, r = await client.delete("/api/labs/busy")
    assert st == 409 and "destroy it" in str(r)
    await client.post("/api/labs/busy/destroy", {"runtime": "fake"})
    for _ in range(50):
        await anyio.sleep(0.1)
        st, lab = await client.get("/api/labs/busy")
        if not lab.get("deployed"):
            break
    st, r = await client.delete("/api/labs/busy")
    assert st == 200


@pytest.mark.anyio
async def test_c9s_deploy_without_kubeconfig_says_what_to_do(tmp_path, monkeypatch):
    monkeypatch.setenv("KUBECONFIG", str(tmp_path / "missing" / "config"))
    real = Client(create_app(tmp_path / "store", fake_runtime=False))
    await real.post("/api/labs", {"name": "dc1", "example": "evpn1"})
    st, body = await real.post("/api/labs/dc1/deploy", {"runtime": "c9s"})
    assert st == 400
    assert "no Kubernetes config" in body["error"] and "c9s-cluster.sh" in body["error"]
