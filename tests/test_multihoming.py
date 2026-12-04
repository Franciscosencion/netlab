from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from netlab.engine import EngineError, resolve
from netlab.lint import lint
from netlab.models import Design, FabricIntent
from netlab.render import clab_topology, render_configs

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples" / "evpnmh"
GOLDEN = Path(__file__).parent / "golden" / "evpnmh"


def raw(name: str) -> dict:
    return yaml.safe_load((EX / name).read_text())


def build(design: dict, intent: dict):
    return resolve(Design.model_validate(design), FabricIntent.model_validate(intent))


@pytest.mark.parametrize("node", ["iedub02-sp01", "iedub02-sp02", "iedub02-lf01", "iedub02-lf02"])
def test_evpnmh_configs_match_proven_lab(node):
    configs = render_configs(build(raw("design.yaml"), raw("intent.yaml")))
    assert configs[node] == (GOLDEN / f"{node}.cfg").read_text()


def test_bonded_host_exec_matches_proven_lab():
    exec_ = clab_topology(build(raw("design.yaml"), raw("intent.yaml")))["topology"]["nodes"]["h1"]["exec"]
    assert exec_[0] == "ip link add bond0 type bond mode 802.3ad lacp_rate fast miimon 100"
    assert "ip addr add 192.168.10.11/24 dev bond0" in exec_
    assert exec_.index("ip link set eth1 master bond0") < exec_.index("ip link set bond0 up")


def francisco_dc1() -> tuple[dict, dict]:
    """The 2-spine / 6-leaf design with three dual-homed hosts, two tenants."""
    nodes = {f"iedub02-sp{s:02d}": {"platform": "ceos", "role": "spine"} for s in (1, 2)}
    nodes.update({f"iedub02-lf{l:02d}": {"platform": "ceos", "role": "leaf"} for l in range(1, 7)})
    nodes.update({f"h{h}": {"platform": "linux", "role": "host"} for h in (1, 2, 3)})
    links = [[f"iedub02-sp{s:02d}:eth{l}", f"iedub02-lf{l:02d}:eth{s}"] for s in (1, 2) for l in range(1, 7)]
    for h, (a, b) in enumerate([(1, 2), (3, 4), (5, 6)], start=1):
        links += [[f"iedub02-lf{a:02d}:eth3", f"h{h}:eth1"], [f"iedub02-lf{b:02d}:eth3", f"h{h}:eth2"]]
    design = {"apiVersion": "netlab.io/v1", "kind": "Design", "metadata": {"name": "dc1"},
              "nodes": nodes, "links": links}
    intent = raw("intent.yaml")
    intent["metadata"]["name"] = "dc1"
    intent["spec"]["design"] = "dc1"
    intent["spec"]["tenants"] = [
        {"name": "blue", "l3vni": 50001, "networks": [
            {"name": "web", "vlan": 10, "l2vni": 10010, "prefix": "192.168.10.0/24", "gateway": "192.168.10.1"}]},
        {"name": "green", "l3vni": 50002, "networks": [
            {"name": "app", "vlan": 20, "l2vni": 10020, "prefix": "192.168.20.0/24", "gateway": "192.168.20.1"}]},
    ]
    intent["spec"]["attachments"] = [
        {"host": "h1", "network": "blue/web", "ip": "192.168.10.11/24"},
        {"host": "h2", "network": "green/app", "ip": "192.168.20.11/24"},
        {"host": "h3", "network": "green/app", "ip": "192.168.20.12/24"},
    ]
    return design, intent


def test_six_leaf_design_with_three_dual_homed_hosts():
    r = build(*francisco_dc1())
    assert lint(r) == []
    pcs = {n: [(p.id, p.esi, p.vlan) for p in s.port_channels] for n, s in r.switches.items() if s.port_channels}
    assert pcs == {
        "iedub02-lf01": [(10, "0000:0000:0000:0000:0010", 10)], "iedub02-lf02": [(10, "0000:0000:0000:0000:0010", 10)],
        "iedub02-lf03": [(11, "0000:0000:0000:0000:0011", 20)], "iedub02-lf04": [(11, "0000:0000:0000:0000:0011", 20)],
        "iedub02-lf05": [(12, "0000:0000:0000:0000:0012", 20)], "iedub02-lf06": [(12, "0000:0000:0000:0000:0012", 20)],
    }
    cfg = render_configs(r)["iedub02-lf04"]
    assert "interface Ethernet3\n   description h2\n   channel-group 11 mode active" in cfg
    assert "lacp system-id 0000.0000.0011" in cfg
    assert "   vxlan vrf green vni 50002" in cfg
    assert r.hosts["h3"].members == ["eth1", "eth2"]


def test_explicit_lag_id_and_auto_ids_skip_it():
    d, i = francisco_dc1()
    i["spec"]["attachments"][1]["lag_id"] = 10  # h2 claims 10
    r = build(d, i)
    ids = {h: r.switches[l].port_channels[0].id for h, l in (("h1", "iedub02-lf01"), ("h2", "iedub02-lf03"), ("h3", "iedub02-lf05"))}
    assert ids == {"h1": 11, "h2": 10, "h3": 12}
    assert r.switches["iedub02-lf03"].port_channels[0].es_import_rt == "00:00:00:00:00:10"


def test_duplicate_explicit_lag_id_rejected():
    d, i = francisco_dc1()
    i["spec"]["attachments"][0]["lag_id"] = 20
    i["spec"]["attachments"][1]["lag_id"] = 20
    with pytest.raises(EngineError, match="lag_id must be unique"):
        build(d, i)


def test_multihoming_needs_evpn():
    d = yaml.safe_load((ROOT / "examples" / "phase0" / "design.yaml").read_text())
    i = yaml.safe_load((ROOT / "examples" / "phase0" / "intent.yaml").read_text())
    d["links"].append(["iedub02-lf02:eth11", "h1:eth2"])
    with pytest.raises(EngineError, match="multihoming needs overlay evpn-vxlan"):
        build(d, i)


def test_two_links_to_same_leaf_rejected():
    d, i = raw("design.yaml"), raw("intent.yaml")
    d["links"] = [l for l in d["links"] if l != ["iedub02-lf02:eth10", "h1:eth2"]] + [["iedub02-lf01:eth12", "h1:eth2"]]
    with pytest.raises(EngineError, match="two links to the same switch"):
        build(d, i)


def test_multihomed_to_spine_rejected():
    d, i = raw("design.yaml"), raw("intent.yaml")
    d["links"] = [l for l in d["links"] if l != ["iedub02-lf02:eth10", "h1:eth2"]] + [["iedub02-sp01:eth9", "h1:eth2"]]
    with pytest.raises(EngineError, match="iedub02-sp01 is not a VTEP"):
        build(d, i)


def test_unattached_cable_reported():
    d, i = raw("design.yaml"), raw("intent.yaml")
    d["nodes"]["h9"] = {"platform": "linux", "role": "host"}
    i["spec"]["attachments"].append({"host": "h9", "network": "blue/web", "ip": "192.168.10.99/24"})
    with pytest.raises(EngineError, match="h9: not cabled"):
        build(d, i)
