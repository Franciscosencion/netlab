"""Branch intent: netlab must build exactly what the series' Ansible example builds."""
from pathlib import Path

import pytest
import yaml

from netlab.engine import EngineError, resolve
from netlab.lint import lint
from netlab.models import Design, FabricIntent
from netlab.render import clab_topology, render_configs

EX = Path(__file__).resolve().parent.parent / "examples" / "branch-ieork01"
GOLDEN = Path(__file__).resolve().parent / "golden" / "branch"


def load(intent_patch=None, design_patch=None):
    d = yaml.safe_load((EX / "design.yaml").read_text())
    i = yaml.safe_load((EX / "intent.yaml").read_text())
    if design_patch:
        design_patch(d)
    if intent_patch:
        intent_patch(i)
    return Design.model_validate(d), FabricIntent.model_validate(i)


def series_part(text: str) -> str:
    """netlab's config up to its own lab access lines: the part the series also generates."""
    return text.split("! netlab lab access\n")[0]


@pytest.mark.parametrize("dev", ["ieork01-wr01", "ieork01-wr02", "ieork01-as01", "ieork01-as02"])
def test_same_config_as_the_series(dev):
    result = resolve(*load())
    got = series_part(render_configs(result)[dev])
    assert got == (GOLDEN / f"{dev}.cfg").read_text()


def test_lab_access_and_hosts():
    result = resolve(*load())
    assert lint(result) == []
    cfg = render_configs(result)["ieork01-wr01"]
    assert "username admin privilege 15" in cfg and cfg.rstrip().endswith("end")
    topo = clab_topology(result)["topology"]["nodes"]
    assert topo["ieork01-as01"]["startup-config"] == "configs/ieork01-as01.cfg"
    h1 = topo["h1"]["exec"]
    assert "ip addr add 10.64.16.101/23 dev eth1" in h1
    # the rest of the corp VRF through the gateway, nothing from other VRFs
    assert "ip route add 10.64.18.0/24 via 10.64.16.1" in h1
    assert not any("10.64.19.0" in c for c in h1)


def test_sides_and_addresses():
    sw = resolve(*load()).switches
    assert (sw["ieork01-wr01"].side, sw["ieork01-wr02"].side) == ("A", "B")
    assert str(sw["ieork01-wr02"].vlans[0].ip) == "10.64.16.3/23"
    assert sw["ieork01-wr02"].vrrp_priority == 100 and sw["ieork01-wr02"].stp_priority == 8192
    assert sw["ieork01-as01"].stp_priority is None and sw["ieork01-as01"].vrfs == []
    assert [i.name for i in sw["ieork01-as01"].user_ports] == ["Ethernet1"]
    assert [i.name for i in sw["ieork01-as01"].trunks] == ["Ethernet49", "Ethernet50"]


def test_no_voice_vlan_gives_a_plain_trunk():
    def patch(i):
        i["spec"]["branch"]["access_ports"] = {"vlan": 10}
    cfg = render_configs(resolve(*load(intent_patch=patch)))["ieork01-as01"]
    assert "phone" not in cfg and "switchport trunk native vlan 10" in cfg


@pytest.mark.parametrize("patch, message", [
    (lambda i: i["spec"]["branch"].update(vrrp_priority_side_b=120), "must be higher than side B"),
    (lambda i: i["spec"]["branch"].update(stp_priority_side_a=5000), "multiple of 4096"),
    (lambda i: i["spec"]["branch"]["access_ports"].update(vlan=55), "not one of the branch VLANs"),
    (lambda i: i["spec"]["branch"]["vlans"].append({"id": 10, "name": "x", "vrf": "corp", "subnet": "10.64.21.0/24"}), "duplicate VLAN id"),
    (lambda i: i["spec"]["attachments"].append({"host": "h1", "network": "voice", "ip": "10.64.18.5/24"}), "unknown branch VLAN"),
    (lambda i: i["spec"].update(tenants=[{"name": "t", "l3vni": 1, "networks": []}]), "no overlay, tenants"),
])
def test_intent_errors(patch, message):
    with pytest.raises(ValueError, match=message):
        load(intent_patch=patch)


def test_design_errors():
    def no_routers(d):
        d["naming"] = "free"  # wr01 as core breaks the naming standard first
        for n in d["nodes"].values():
            if n["role"] == "wan-router":
                n["role"] = "core"
    with pytest.raises(EngineError, match="at least one device with role 'wan-router'"):
        resolve(*load(design_patch=no_routers))

    def bad_ip(i):
        i["spec"]["attachments"][0]["ip"] = "10.64.30.5/24"
    with pytest.raises(EngineError, match="is not in 10.64.16.0/23"):
        resolve(*load(intent_patch=bad_ip))


def test_fabric_intents_still_need_pools():
    with pytest.raises(ValueError, match="pools is required"):
        FabricIntent.model_validate({"metadata": {"name": "x"}, "spec": {"design": "x"}})
