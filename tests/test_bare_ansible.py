"""Bare deploy mode and the Ansible inventory."""
from __future__ import annotations

import anyio
import pytest
import yaml

from netlab.ansible import group_name, inventory
from netlab.api.app import create_app
from netlab.models import Design
from netlab.render import NO_INTERNET, bare_topology, render_bare
from test_api import Client

EVPNMH = yaml.safe_load(open("examples/evpnmh/design.yaml"))


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_bare_config_is_minimal():
    cfgs = render_bare(Design.model_validate(EVPNMH))
    assert set(cfgs) == {"iedub02-sp01", "iedub02-sp02", "iedub02-lf01", "iedub02-lf02"}
    leaf = cfgs["iedub02-lf01"]
    assert leaf.startswith("hostname iedub02-lf01\nusername admin privilege 15 role network-admin secret admin\n")
    assert "service routing protocols model multi-agent" in leaf
    assert "management api http-commands" in leaf
    for absent in ("interface Ethernet", "router bgp", "ip routing", "\nvlan", "ip route 0.0.0.0/0"):
        assert absent not in leaf


def test_bare_keeps_internet_choice():
    d = dict(EVPNMH, nodes={**EVPNMH["nodes"], "iedub02-lf01": {"platform": "ceos", "role": "leaf", "internet": True}})
    design = Design.model_validate(d)
    assert "ip route 0.0.0.0/0 egress-vrf mgmt 172.20.20.1" in render_bare(design)["iedub02-lf01"]
    nodes = bare_topology(design)["topology"]["nodes"]
    assert nodes["h1"]["exec"] == [NO_INTERNET]          # hosts: only the internet policy
    assert nodes["iedub02-lf01"]["startup-config"] == "configs/iedub02-lf01.cfg"
    assert len(bare_topology(design)["topology"]["links"]) == 8


def test_inventory_groups_and_connection():
    design = Design.model_validate(EVPNMH)
    ports = {n: 22001 + i for i, n in enumerate(sorted(design.nodes))}
    text = inventory(design, ports)
    assert text.startswith("# Ansible inventory for netlab lab evpnmh")
    inv = yaml.safe_load(text)["all"]
    eos = inv["children"]["eos"]
    assert eos["vars"]["ansible_connection"] == "ansible.netcommon.network_cli"
    assert eos["vars"]["ansible_network_os"] == "arista.eos.eos"
    assert eos["vars"]["ansible_become_method"] == "enable"
    assert eos["hosts"]["iedub02-lf01"] == {"ansible_host": "127.0.0.1", "ansible_port": ports["iedub02-lf01"]}
    assert list(inv["children"]["linux_hosts"]["hosts"]) == ["h1", "h2", "h3"]
    assert set(inv["children"]["spine"]["hosts"]) == {"iedub02-sp01", "iedub02-sp02"}
    assert set(inv["children"]["leaf"]["hosts"]) == {"iedub02-lf01", "iedub02-lf02"}


def test_group_names_are_ansible_safe():
    assert group_name("leaf") == "leaf"
    assert group_name("border-leaf") == "border_leaf"
    assert group_name("1st") == "g_1st"


def test_series_style_names_work():
    d = {"metadata": {"name": "ieork01"}, "nodes": {
        "ieork01-wr01": {"platform": "ceos", "role": "wan-router"},
        "ieork01-as01": {"platform": "ceos", "role": "access"},
        "usdal01-as01": {"platform": "ceos", "role": "access"},
        "lab-tool": {"platform": "ceos", "role": "probe"}},
        "links": [["ieork01-wr01:eth3", "ieork01-as01:eth49"]]}
    design = Design.model_validate(d)
    assert render_bare(design)["ieork01-wr01"].startswith("hostname ieork01-wr01\n")
    ports = {n: 22001 + i for i, n in enumerate(design.nodes)}
    groups = yaml.safe_load(inventory(design, ports))["all"]["children"]
    # the same group names as the series' automation example
    assert set(groups["wan_router"]["hosts"]) == {"ieork01-wr01"}
    assert set(groups["access_switch"]["hosts"]) == {"ieork01-as01", "usdal01-as01"}
    assert set(groups["site_ieork01"]["hosts"]) == {"ieork01-wr01", "ieork01-as01"}
    assert set(groups["site_usdal01"]["hosts"]) == {"usdal01-as01"}
    assert set(groups["probe"]["hosts"]) == {"lab-tool"}          # unknown roles keep their name
    assert not any(g.startswith("site_lab") for g in groups)       # no site from a non-standard name


async def wait(c, lab):
    for _ in range(80):
        await anyio.sleep(0.1)
        st, job = await c.get(f"/api/labs/{lab}/job")
        if job["state"] != "running":
            return job


@pytest.mark.anyio
async def test_bare_deploy_ignores_a_broken_intent(tmp_path):
    c = Client(create_app(tmp_path, fake_runtime=True))
    await c.post("/api/labs", {"name": "dc1", "example": "evpnmh"})
    # an intent that cannot render: a role without an ASN
    st, lab = await c.get("/api/labs/dc1")
    d = lab["design"]; d["nodes"]["border1"] = {"platform": "ceos", "role": "border"}; d["naming"] = "free"
    await c.put("/api/labs/dc1/design", d)
    st, r = await c.post("/api/labs/dc1/deploy", {"config": "intent"})
    assert st == 400
    st, r = await c.post("/api/labs/dc1/deploy", {"config": "bare"})
    assert st == 202
    assert (await wait(c, "dc1"))["state"] == "succeeded"
    st, s = await c.get("/api/labs/dc1/status")
    assert s["deployed"]["config"] == "bare"
    cfg = (tmp_path / "labs" / "dc1" / "build" / "configs" / "border1.cfg").read_text()
    assert cfg.startswith("hostname border1")
    st, r = await c.post("/api/labs/dc1/deploy", {"config": "weird"})
    assert st == 400


@pytest.mark.anyio
async def test_inventory_needs_ssh_access(tmp_path):
    c = Client(create_app(tmp_path, fake_runtime=True))
    await c.post("/api/labs", {"name": "dc1", "example": "evpnmh"})
    await c.post("/api/labs/dc1/deploy", {"config": "bare"})
    await wait(c, "dc1")
    st, r = await c.get("/api/labs/dc1/ansible/inventory")
    assert st == 400 and "SSH access" in r["error"]
    await c.post("/api/labs/dc1/ssh", {"enabled": True})
    st, text = await c.get("/api/labs/dc1/ansible/inventory")
    assert st == 200
    inv = yaml.safe_load(text)["all"]["children"]
    assert inv["eos"]["hosts"]["iedub02-lf01"]["ansible_port"] >= 22001


@pytest.mark.anyio
async def test_ui_files_are_revalidated(tmp_path):
    app = create_app(tmp_path, fake_runtime=True)
    headers = {}

    async def send(msg):
        if msg["type"] == "http.response.start":
            headers.update({k.decode(): v.decode() for k, v in msg["headers"]})

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    for path in ("/app.js", "/"):
        headers.clear()
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
                 "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
                 "root_path": "", "headers": [], "client": ("t", 1), "server": ("t", 80)}
        await app(scope, receive, send)
        assert headers.get("cache-control") == "no-cache", path


def test_branch_example_matches_the_series(tmp_path):
    from netlab.store import Store
    store = Store(tmp_path)
    lab = store.create("cork", "branch-ieork01")
    design = Design.model_validate(yaml.safe_load(lab["design_yaml"]))
    assert render_bare(design)["ieork01-wr01"].startswith("hostname ieork01-wr01\n")
    ports = {n: 22001 + i for i, n in enumerate(design.nodes)}
    groups = yaml.safe_load(inventory(design, ports))["all"]["children"]
    # the groups the series' playbooks expect, and the test hosts kept out of the site
    assert set(groups["wan_router"]["hosts"]) == {"ieork01-wr01", "ieork01-wr02"}
    assert set(groups["access_switch"]["hosts"]) == {"ieork01-as01", "ieork01-as02"}
    assert set(groups["site_ieork01"]["hosts"]) == {"ieork01-wr01", "ieork01-wr02", "ieork01-as01", "ieork01-as02"}
    # the cabling plan of branch_medium.yml
    links = {(l.a.node, l.a.iface, l.b.node, l.b.iface) for l in design.links}
    assert ("ieork01-wr02", "eth4", "ieork01-as02", "eth50") in links
