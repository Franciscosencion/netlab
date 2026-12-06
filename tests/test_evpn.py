from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from netlab.engine import EngineError, resolve
from netlab.lint import lint
from netlab.models import Design, FabricIntent
from netlab.render import NO_INTERNET, clab_topology, fabric_default, render_configs

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples" / "evpn1"
GOLDEN = Path(__file__).parent / "golden" / "evpn1"


def raw(name: str) -> dict:
    return yaml.safe_load((EX / name).read_text())


def build(design: dict, intent: dict):
    return resolve(Design.model_validate(design), FabricIntent.model_validate(intent))


@pytest.mark.parametrize("node", ["iedub02-sp01", "iedub02-sp02", "iedub02-lf01", "iedub02-lf02"])
def test_evpn1_configs_match_proven_lab(node):
    configs = render_configs(build(raw("design.yaml"), raw("intent.yaml")))
    assert configs[node] == (GOLDEN / f"{node}.cfg").read_text()


def test_evpn1_lint_clean():
    assert lint(build(raw("design.yaml"), raw("intent.yaml"))) == []


def test_vtep_addresses_follow_loopback_offset():
    r = build(raw("design.yaml"), raw("intent.yaml"))
    assert {k: str(v) for k, v in r.allocations.vteps.items()} == {
        "iedub02-lf01": "10.0.1.3/32",
        "iedub02-lf02": "10.0.1.4/32",
    }
    assert r.switches["iedub02-sp01"].vtep is None


def test_evpn_sessions_spine_to_every_leaf():
    r = build(raw("design.yaml"), raw("intent.yaml"))
    assert [n.ip for n in r.switches["iedub02-sp01"].evpn_neighbors] == ["10.0.0.3", "10.0.0.4"]
    assert [n.ip for n in r.switches["iedub02-lf02"].evpn_neighbors] == ["10.0.0.1", "10.0.0.2"]
    assert r.switches["iedub02-sp01"].route_server and not r.switches["iedub02-lf01"].route_server


def test_hosts_route_only_inside_their_vrf():
    topo = clab_topology(build(raw("design.yaml"), raw("intent.yaml")))
    assert topo["topology"]["nodes"]["h4"]["exec"] == [
        "ip addr add 192.168.20.14/24 dev eth1",
        "ip route add 192.168.10.0/24 via 192.168.20.1",
        fabric_default("192.168.20.1", "eth1"),
    ]


def test_two_hosts_same_vlan_same_leaf_allowed():
    d, i = raw("design.yaml"), raw("intent.yaml")
    d["nodes"]["h5"] = {"platform": "linux", "role": "host"}
    d["links"].append(["iedub02-lf01:eth12", "h5:eth1"])
    i["spec"]["attachments"].append({"host": "h5", "network": "blue/web", "ip": "192.168.10.15/24"})
    r = build(d, i)
    access = [x for x in r.switches["iedub02-lf01"].interfaces if x.kind == "access-l2"]
    assert [(x.name, x.vlan) for x in access] == [("Ethernet10", 10), ("Ethernet11", 20), ("Ethernet12", 10)]
    assert lint(r) == []


def test_second_tenant_renders_second_vrf():
    i = raw("intent.yaml")
    i["spec"]["tenants"].append(
        {"name": "red", "l3vni": 50002, "networks": [
            {"name": "db", "vlan": 30, "l2vni": 10030, "prefix": "172.16.30.0/24", "gateway": "172.16.30.1"}
        ]}
    )
    cfg = render_configs(build(raw("design.yaml"), i))["iedub02-lf01"]
    assert "vrf instance red" in cfg
    assert "   vxlan vrf red vni 50002" in cfg
    assert "interface Vlan30\n   vrf red\n   ip address virtual 172.16.30.1/24" in cfg
    assert "rd 10.0.0.3:50002" in cfg


def test_bigger_evpn_fabric_lint_clean():
    d, i = raw("design.yaml"), raw("intent.yaml")
    d["nodes"] = {f"iedub02-sp{s:02d}": {"platform": "ceos", "role": "spine"} for s in (1, 2)}
    d["nodes"].update({f"iedub02-lf{l:02d}": {"platform": "ceos", "role": "leaf"} for l in range(1, 7)})
    d["links"] = [[f"iedub02-sp{s:02d}:eth{l}", f"iedub02-lf{l:02d}:eth{s}"] for s in (1, 2) for l in range(1, 7)]
    i["spec"]["attachments"] = []
    r = build(d, i)
    assert lint(r) == []
    assert len(r.switches["iedub02-sp02"].evpn_neighbors) == 6
    assert str(r.allocations.vteps["iedub02-lf06"]) == "10.0.1.8/32"


# ---------------------------------------------------------------- errors


def test_duplicate_vni_rejected():
    i = raw("intent.yaml")
    i["spec"]["tenants"][0]["networks"][1]["l2vni"] = 10010
    with pytest.raises(ValidationError, match="duplicate VNI: 10010"):
        FabricIntent.model_validate(i)


def test_l3vni_clashing_with_l2vni_rejected():
    i = raw("intent.yaml")
    i["spec"]["tenants"][0]["l3vni"] = 10020
    with pytest.raises(ValidationError, match="duplicate VNI"):
        FabricIntent.model_validate(i)


def test_missing_vtep_pool_rejected():
    i = raw("intent.yaml")
    del i["spec"]["pools"]["vtep"]
    with pytest.raises(ValidationError, match="needs pools.vtep"):
        FabricIntent.model_validate(i)


def test_tenants_without_evpn_rejected():
    i = raw("intent.yaml")
    i["spec"]["overlay"] = {"type": "none"}
    with pytest.raises(ValidationError, match="tenants need overlay"):
        FabricIntent.model_validate(i)


def test_unknown_overlay_role_rejected():
    i = raw("intent.yaml")
    i["spec"]["overlay"]["vtep_roles"] = ["border"]
    with pytest.raises(ValidationError, match="overlay role 'border'"):
        FabricIntent.model_validate(i)


def test_host_on_spine_rejected():
    d, i = raw("design.yaml"), raw("intent.yaml")
    d["nodes"]["h5"] = {"platform": "linux", "role": "host"}
    d["links"].append(["iedub02-sp01:eth5", "h5:eth1"])
    i["spec"]["attachments"].append({"host": "h5", "network": "blue/web", "ip": "192.168.10.15/24"})
    with pytest.raises(EngineError, match="iedub02-sp01 is not a VTEP"):
        build(d, i)


def test_attachment_must_name_tenant():
    i = raw("intent.yaml")
    i["spec"]["attachments"][0]["network"] = "web"
    with pytest.raises(ValidationError, match="unknown network 'web'"):
        FabricIntent.model_validate(i)
