from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from netlab.ansible import inventory
from netlab.engine import EngineError, resolve
from netlab.models import Design, FabricIntent
from netlab.platforms import PLATFORMS
from netlab.render import bare_topology

EX = Path(__file__).resolve().parents[1] / "examples" / "sonic1"


def design() -> Design:
    return Design.model_validate(yaml.safe_load((EX / "design.yaml").read_text()))


def test_sonic_port_names():
    p = PLATFORMS["sonic"]
    assert [p.native_iface(f"eth{i}") for i in (1, 2, 3, 10)] == ["Ethernet0", "Ethernet4", "Ethernet8", "Ethernet36"]
    assert p.clab_kind == "sonic-vm" and p.vm and p.is_switch


def test_bare_topology_boots_sonic_with_its_default_config():
    nodes = bare_topology(design())["topology"]["nodes"]
    assert nodes["iedub03-lf01"] == {"kind": "sonic-vm", "image": "kind-registry:5000/sonic-vm:latest"}
    assert nodes["iedub03-sp01"]["kind"] == "arista_ceos" and "startup-config" in nodes["iedub03-sp01"]


def test_intent_mode_says_sonic_has_no_templates_yet():
    d = yaml.safe_load((EX / "design.yaml").read_text())
    i = {"apiVersion": "netlab.io/v1", "kind": "FabricIntent", "metadata": {"name": "x"},
         "spec": {"design": "sonic1", "pools": {"loopback": "10.0.0.0/24", "p2p": "10.255.0.0/24",
                                                "asn": {"spine": 65000, "leaf": "65101-65199"}},
                  "underlay": {"protocol": "ebgp"}}}
    with pytest.raises(EngineError, match="no config templates for sonic yet"):
        resolve(Design.model_validate(d), FabricIntent.model_validate(i))


def test_ansible_puts_sonic_in_its_own_group():
    inv = yaml.safe_load(inventory(design(), {n: 2200 + k for k, n in enumerate(design().nodes)}))
    sonic = inv["all"]["children"]["sonic"]
    assert set(sonic["hosts"]) == {"iedub03-lf01", "iedub03-lf02"}
    assert sonic["vars"]["ansible_user"] == "admin" and sonic["vars"]["ansible_become"]
    assert "iedub03-lf01" not in inv["all"]["children"]["eos"]["hosts"]
