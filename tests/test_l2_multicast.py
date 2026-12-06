from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from netlab.engine import EngineError, resolve
from netlab.lint import lint
from netlab.models import Design, FabricIntent
from netlab.render import render_configs

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples" / "evpnmcast"
GOLDEN = Path(__file__).parent / "golden" / "evpnmcast"
NODES = ["iedub02-sp01", "iedub02-sp02"] + [f"iedub02-lf0{i}" for i in range(1, 5)]


def raw(name: str, ex: Path = EX) -> dict:
    return yaml.safe_load((ex / name).read_text())


def build(design: dict | None = None, intent: dict | None = None):
    return resolve(Design.model_validate(design or raw("design.yaml")),
                   FabricIntent.model_validate(intent or raw("intent.yaml")))


@pytest.mark.parametrize("node", NODES)
def test_evpnmcast_configs_match_golden(node):
    assert render_configs(build())[node] == (GOLDEN / f"{node}.cfg").read_text()


def test_article_values():
    r = build()
    lf01 = r.switches["iedub02-lf01"]
    assert (lf01.asn, str(lf01.loopback.ip), str(lf01.vtep.ip)) == (65101, "10.255.0.3", "10.255.1.3")
    assert lf01.vlans[0].mcast_group == "232.1.1.10"
    assert [r.switches[f"iedub02-lf0{i}"].igmp_querier for i in range(1, 5)] == \
        ["10.255.10.3", "10.255.10.4", "10.255.10.5", "10.255.10.6"]
    c = render_configs(r)["iedub02-lf01"]
    for line in ("   vxlan vlan 10 multicast group 232.1.1.10\n", "      redistribute igmp\n",
                 "ip igmp snooping vlan 10 querier address 10.255.10.3\n", "   pim ipv4 sparse-mode\n",
                 "      rd 10.255.0.3:10010\n", "      rd 10.255.0.3:10\n"):
        assert line in c
    assert lint(r) == []


def test_spines_run_pim_but_no_igmp():
    c = render_configs(build())["iedub02-sp01"]
    assert c.count("   pim ipv4 sparse-mode\n") == 4 and "router multicast" in c
    assert "igmp" not in c and "Vxlan1" not in c


def test_querier_falls_back_to_loopback0():
    i = raw("intent.yaml")
    del i["spec"]["multicast"]["l2"]["querier_pool"]
    r = build(intent=i)
    assert r.switches["iedub02-lf02"].igmp_querier == "10.255.0.4"
    assert "Loopback10" not in render_configs(r)["iedub02-lf02"]


def test_underlay_group_override_and_uniqueness():
    i = raw("intent.yaml")
    i["spec"]["tenants"][0]["networks"][0]["underlay_group"] = "232.9.9.9"
    assert build(intent=i).switches["iedub02-lf03"].vlans[0].mcast_group == "232.9.9.9"
    i["spec"]["tenants"][0]["networks"].append(
        {"name": "vlan20", "vlan": 20, "l2vni": 10020, "prefix": "10.10.20.0/24",
         "gateway": "10.10.20.1", "underlay_group": "232.9.9.9"})
    with pytest.raises(EngineError, match="share underlay group 232.9.9.9"):
        build(intent=i)


def test_pool_without_room_for_the_vlan():
    i = raw("intent.yaml")
    i["spec"]["multicast"]["l2"]["underlay_pool"] = "232.1.1.0/29"
    with pytest.raises(EngineError, match="no host offset 10 for VLAN 10"):
        build(intent=i)


def test_pool_outside_ssm_rejected():
    i = raw("intent.yaml")
    i["spec"]["multicast"]["l2"]["underlay_pool"] = "239.1.1.0/24"
    with pytest.raises(ValidationError, match="SSM range"):
        FabricIntent.model_validate(i)


def test_multicast_needs_evpn():
    i = raw("intent.yaml")
    i["spec"]["overlay"] = {"type": "none"}
    i["spec"]["tenants"] = []
    i["spec"]["networks"] = [{"name": "n", "prefix": "10.10.10.0/24", "gateway": "10.10.10.1"}]
    with pytest.raises(ValidationError, match="multicast.l2 needs overlay type evpn-vxlan"):
        FabricIntent.model_validate(i)


def test_multicast_with_mlag_is_not_supported_yet():
    mlag = ROOT / "examples" / "evpnmlag"
    i = raw("intent.yaml", mlag)
    i["spec"]["multicast"] = {"l2": {}}
    with pytest.raises(EngineError, match="MLAG leaf pairs is not supported yet"):
        build(raw("design.yaml", mlag), i)


def test_without_multicast_nothing_changes():
    c = render_configs(build(intent={**raw("intent.yaml"), "spec": {
        k: v for k, v in raw("intent.yaml")["spec"].items() if k != "multicast"}}))
    for word in ("pim", "igmp", "router multicast", "multicast group", "Loopback10"):
        assert all(word not in cfg for cfg in c.values())
