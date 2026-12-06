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
    assert [r.switches[f"iedub02-lf0{i}"].vrf_loopbacks["VRF10"] for i in range(1, 5)] == \
        ["10.255.10.3", "10.255.10.4", "10.255.10.5", "10.255.10.6"]
    c = render_configs(r)["iedub02-lf01"]
    for line in ("   vxlan vlan 10 multicast group 232.1.1.10\n", "      redistribute igmp\n",
                 "ip igmp snooping vlan 10 querier address 10.255.10.3\n", "   pim ipv4 sparse-mode\n",
                 "interface Loopback10\n   description VRF10 multicast (IGMP querier, PIM source)\n   vrf VRF10\n",
                 "      rd 10.255.0.3:10010\n", "      rd 10.255.0.3:10\n"):
        assert line in c
    assert lint(r) == []


def test_spines_run_pim_but_no_igmp():
    c = render_configs(build())["iedub02-sp01"]
    assert c.count("   pim ipv4 sparse-mode\n") == 4 and "router multicast" in c
    assert "igmp" not in c and "Vxlan1" not in c


def test_l2_needs_a_querier_loopback_in_each_vrf():
    i = raw("intent.yaml")
    del i["spec"]["tenants"][0]["multicast"]
    with pytest.raises(ValidationError, match="tenant VRF10: multicast.l2 needs multicast.loopback_pool"):
        FabricIntent.model_validate(i)


def test_querier_loopback_id_is_configurable():
    i = raw("intent.yaml")
    i["spec"]["tenants"][0]["multicast"]["loopback_id"] = 210
    c = render_configs(build(intent=i))["iedub02-lf02"]
    assert "interface Loopback210\n" in c and "querier address 10.255.10.4\n" in c
    i["spec"]["tenants"][0]["multicast"]["loopback_id"] = 1
    with pytest.raises(ValidationError, match="greater than or equal to 3"):
        FabricIntent.model_validate(i)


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


MIX = ROOT / "examples" / "evpnmcastmix"


@pytest.mark.parametrize("node", NODES)
def test_evpnmcastmix_configs_match_golden(node):
    r = build(raw("design.yaml", MIX), raw("intent.yaml", MIX))
    assert render_configs(r)[node] == (Path(__file__).parent / "golden" / "evpnmcastmix" / f"{node}.cfg").read_text()


def test_mlag_pair_keeps_unique_vteps_and_shares_loopback2():
    r = build(raw("design.yaml", MIX), raw("intent.yaml", MIX))
    lf01, lf02 = r.switches["iedub02-lf01"], r.switches["iedub02-lf02"]
    assert (str(lf01.vtep.ip), str(lf02.vtep.ip)) == ("10.255.1.3", "10.255.1.4")
    assert lf01.mlag_vtep == lf02.mlag_vtep and str(lf01.mlag_vtep.ip) == "10.255.2.3"
    assert lf01.asn == lf02.asn
    assert r.switches["iedub02-lf03"].mlag_vtep is None
    c = render_configs(r)["iedub02-lf01"]
    for line in ("   vxlan source-interface Loopback1\n", "   vxlan mlag source-interface Loopback2\n",
                 "   neighbor MLAG-PEER route-map RM-MLAG-PEER-IN in\n", "   set origin incomplete\n",
                 "      network 10.255.2.3/32\n", "   mlag 10\n", "      redistribute igmp\n"):
        assert line in c
    assert "evpn ethernet-segment" in render_configs(r)["iedub02-lf03"]
    assert lint(r) == []


def test_multicast_mlag_needs_the_shared_pool():
    i = raw("intent.yaml", MIX)
    del i["spec"]["pools"]["mlag_vtep"]
    with pytest.raises(EngineError, match="needs pools.mlag_vtep"):
        build(raw("design.yaml", MIX), i)


def test_mlag_without_multicast_is_unchanged():
    mlag = ROOT / "examples" / "evpnmlag"
    r = build(raw("design.yaml", mlag), raw("intent.yaml", mlag))
    assert r.switches["iedub02-lf01"].vtep == r.switches["iedub02-lf02"].vtep
    assert "Loopback2" not in render_configs(r)["iedub02-lf01"]


def test_without_multicast_nothing_changes():
    i = raw("intent.yaml")
    del i["spec"]["multicast"]
    del i["spec"]["tenants"][0]["multicast"]
    c = render_configs(build(intent=i))
    for word in ("pim", "igmp", "router multicast", "multicast group", "Loopback10"):
        assert all(word not in cfg for cfg in c.values())
