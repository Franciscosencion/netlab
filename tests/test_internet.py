from __future__ import annotations

from pathlib import Path

import yaml

from netlab.engine import resolve
from netlab.models import Design, FabricIntent
from netlab.render import NO_INTERNET, clab_topology, fabric_default, render_configs

EX = Path(__file__).resolve().parents[1] / "examples" / "evpn1"


def build(mut=None):
    d = yaml.safe_load((EX / "design.yaml").read_text())
    i = yaml.safe_load((EX / "intent.yaml").read_text())
    if mut:
        mut(d)
    return resolve(Design.model_validate(d), FabricIntent.model_validate(i))


def test_default_is_off_for_hosts_and_switches():
    r = build()
    nodes = clab_topology(r)["topology"]["nodes"]
    # a host on a fabric network: default route through the anycast gateway, cluster ranges on eth0
    h1 = r.hosts["h1"]
    assert nodes["h1"]["exec"][-1] == fabric_default(h1.gateway, h1.iface)
    assert f"ip route replace default via {h1.gateway} dev {h1.iface}" in nodes["h1"]["exec"][-1]
    assert "10.0.0.0/8" not in nodes["h1"]["exec"][-1] and "10.244.0.0/16" in nodes["h1"]["exec"][-1]
    assert "ip route 0.0.0.0/0" not in render_configs(r)["iedub02-lf01"]


def test_host_with_internet_keeps_default_route():
    r = build(lambda d: d["nodes"]["h1"].update(internet=True))
    exec_ = clab_topology(r)["topology"]["nodes"]["h1"]["exec"]
    assert not any("default" in c for c in exec_)  # keeps the management default route
    h2 = r.hosts["h2"]
    assert clab_topology(r)["topology"]["nodes"]["h2"]["exec"][-1] == fabric_default(h2.gateway, h2.iface)


def test_ceos_with_internet_gets_default_route_and_dns():
    r = build(lambda d: d["nodes"]["iedub02-lf01"].update(internet=True))
    cfg = render_configs(r)["iedub02-lf01"]
    # internet through the management VRF: the default VRF gets a route that leaves through it
    assert "ip name-server vrf mgmt 1.1.1.1\nip name-server vrf mgmt 8.8.8.8\nip route 0.0.0.0/0 egress-vrf mgmt 172.20.20.1\n!" in cfg
    assert cfg.index("ip route 0.0.0.0/0") < cfg.index("router bgp")
    assert "ip route 0.0.0.0/0" not in render_configs(r)["iedub02-lf02"]


def test_custom_mgmt_gateway():
    def mut(d):
        d["mgmt_gateway"] = "172.31.0.1"
        d["nodes"]["iedub02-sp01"]["internet"] = True
    assert "ip route 0.0.0.0/0 egress-vrf mgmt 172.31.0.1" in render_configs(build(mut))["iedub02-sp01"]


def test_unattached_host_still_gets_internet_policy():
    def mut(d):
        d["nodes"]["jump"] = {"platform": "linux", "role": "host"}
    nodes = clab_topology(build(mut))["topology"]["nodes"]
    assert nodes["jump"]["exec"] == [NO_INTERNET]


def test_unattached_host_with_internet_has_no_exec():
    def mut(d):
        d["nodes"]["jump"] = {"platform": "linux", "role": "host", "internet": True}
    assert "exec" not in clab_topology(build(mut))["topology"]["nodes"]["jump"]


def test_ceos_management_in_its_own_vrf():
    from netlab.render import clab_topology
    r = build()
    nodes = clab_topology(r)["topology"]["nodes"]
    assert nodes["iedub02-lf01"]["env"] == {"CLAB_MGMT_VRF": "mgmt"}
    assert "env" not in nodes["h1"]
    cfg = render_configs(r)["iedub02-lf01"]
    assert "management ssh\n   vrf mgmt\n      no shutdown" in cfg and "vrf instance mgmt" in cfg
    # the interface moves into the VRF and keeps the address containerlab gives it
    assert "interface Management0\n   vrf mgmt keep-ip-addresses" in cfg
    assert "ip route vrf mgmt 0.0.0.0/0 172.20.20.1" in cfg
