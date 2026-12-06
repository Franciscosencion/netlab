from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from netlab.engine import EngineError, resolve
from netlab.lint import lint
from netlab.models import Design, FabricIntent
from netlab.render import clab_topology, render_configs

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples" / "evpnoism"
GOLDEN = Path(__file__).parent / "golden" / "evpnoism"
NODES = ["iedub02-sp01", "iedub02-sp02"] + [f"iedub02-lf0{i}" for i in range(1, 5)]


def raw(name: str, ex: Path = EX) -> dict:
    return yaml.safe_load((ex / name).read_text())


def build(design: dict | None = None, intent: dict | None = None):
    return resolve(Design.model_validate(design or raw("design.yaml")),
                   FabricIntent.model_validate(intent or raw("intent.yaml")))


@pytest.mark.parametrize("node", NODES)
def test_evpnoism_configs_match_golden(node):
    assert render_configs(build())[node] == (GOLDEN / f"{node}.cfg").read_text()


def test_oism_leaf():
    r = build()
    c = render_configs(r)["iedub02-lf01"]
    for line in ("   vxlan vrf VRF10 multicast group 232.1.1.1\n", "      evpn multicast\n",
                 "   vrf VRF10\n      ipv4\n         routing\n", "   ip igmp\n",
                 "   pim ipv4 local-interface Loopback10\n", "   ip address 10.255.10.3/32\n"):
        assert line in c
    assert "redistribute igmp" not in c and "vxlan vlan 10 multicast group" not in c
    assert "pim ipv4 sparse-mode\n" not in c.split("interface Vlan10")[1].split("!")[0]  # not on non-MLAG SVIs
    assert lint(r) == []


def test_spines_carry_only_the_underlay():
    c = render_configs(build())["iedub02-sp02"]
    assert c.count("   pim ipv4 sparse-mode\n") == 4 and "vrf VRF10" not in c and "igmp" not in c


def test_hosts_route_multicast_into_the_fabric():
    topo = clab_topology(build())["topology"]["nodes"]
    assert "ip route add 224.0.0.0/4 dev bond0" in topo["source"]["exec"]
    assert "ip route add 224.0.0.0/4 dev bond0" in topo["receiver"]["exec"]


def test_default_vrf_group_from_pool():
    i = raw("intent.yaml")
    del i["spec"]["tenants"][0]["multicast"]["underlay_group"]
    assert build(intent=i).switches["iedub02-lf02"].vrfs[0].mcast_group == "232.1.0.1"


def test_vrf_and_vlan_cannot_share_a_group():
    i = raw("intent.yaml")
    i["spec"]["multicast"]["l2"] = {"underlay_pool": "232.1.1.0/24"}
    i["spec"]["tenants"][0]["networks"][0]["underlay_group"] = "232.1.1.1"
    with pytest.raises(EngineError, match="VRF VRF10 and VLAN 10 share underlay group 232.1.1.1"):
        build(intent=i)


def test_tenant_multicast_needs_l2_or_irb_and_irb_needs_a_tenant():
    i = raw("intent.yaml")
    del i["spec"]["multicast"]["irb"]
    with pytest.raises(ValidationError, match="add multicast.l2 or multicast.irb"):
        FabricIntent.model_validate(i)
    i = raw("intent.yaml")
    del i["spec"]["tenants"][0]["multicast"]
    with pytest.raises(ValidationError, match="no tenant sets multicast"):
        FabricIntent.model_validate(i)
    i = raw("intent.yaml")
    i["spec"]["multicast"] = {"l2": {}}
    with pytest.raises(ValidationError, match="underlay_group needs multicast.irb"):
        FabricIntent.model_validate(i)


def test_oism_on_mlag_pair():
    mix = ROOT / "examples" / "evpnmcastmix"
    d = raw("design.yaml", mix)
    i = raw("intent.yaml")
    i["spec"]["pools"]["mlag_vtep"] = "10.255.2.0/27"
    i["spec"]["design"] = d["metadata"]["name"]
    r = build(d, i)
    lf01 = r.switches["iedub02-lf01"]
    assert lf01.mlag_vtep is not None and lf01.vtep != r.switches["iedub02-lf02"].vtep
    c = render_configs(r)["iedub02-lf01"]
    svi = c.split("interface Vlan10\n")[1].split("!")[0]
    assert "   pim ipv4 sparse-mode\n" in svi and "   pim ipv4 local-interface Loopback10\n" in svi
    assert "   vxlan mlag source-interface Loopback2\n" in c
    assert "pim ipv4 sparse-mode" not in render_configs(r)["iedub02-lf03"].split("interface Vlan10\n")[1].split("!")[0]
