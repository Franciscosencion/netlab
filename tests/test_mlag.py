from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from netlab.engine import EngineError, resolve
from netlab.models import Design, FabricIntent
from netlab.render import clab_topology, render_configs

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples" / "evpnmlag"
GOLDEN = Path(__file__).parent / "golden" / "evpnmlag"
NODES = [f"iedub02-sp0{i}" for i in (1, 2)] + [f"iedub02-lf0{i}" for i in (1, 2, 3, 4)]


def raw(name: str) -> dict:
    return yaml.safe_load((EX / name).read_text())


def build(design: dict | None = None, intent: dict | None = None):
    return resolve(Design.model_validate(design or raw("design.yaml")),
                   FabricIntent.model_validate(intent or raw("intent.yaml")))


@pytest.mark.parametrize("node", NODES)
def test_evpnmlag_configs_match_golden(node):
    assert render_configs(build())[node] == (GOLDEN / f"{node}.cfg").read_text()


def test_pair_shares_vtep_and_asn():
    sw = build().switches
    assert sw["iedub02-lf01"].vtep == sw["iedub02-lf02"].vtep
    assert sw["iedub02-lf03"].vtep == sw["iedub02-lf04"].vtep
    assert sw["iedub02-lf01"].vtep != sw["iedub02-lf03"].vtep
    assert sw["iedub02-lf01"].loopback != sw["iedub02-lf02"].loopback
    assert sw["iedub02-lf01"].asn == sw["iedub02-lf02"].asn == 65101
    assert sw["iedub02-lf03"].asn == sw["iedub02-lf04"].asn == 65102


def test_peer_link_is_not_a_fabric_link():
    sw = build().switches["iedub02-lf01"]
    assert sw.mlag.peer == "iedub02-lf02"
    assert sw.mlag.peer_link == ["Ethernet7", "Ethernet8"]
    assert all(n.peer_node != "iedub02-lf02" for n in sw.bgp_neighbors)
    peer = build().switches["iedub02-lf02"].mlag
    assert sw.mlag.peer_ip == str(peer.ip.ip) and peer.peer_ip == str(sw.mlag.ip.ip)
    assert sw.mlag.l3_peer_ip == str(peer.l3_ip.ip)


def test_dual_homed_host_gets_mlag_port_channel():
    r = build()
    for leaf in ("iedub02-lf01", "iedub02-lf02"):
        (pc,) = r.switches[leaf].port_channels
        assert (pc.id, pc.mlag, pc.esi) == (10, 10, None)
    assert "   mlag 10\n" in render_configs(r)["iedub02-lf01"]
    assert "evpn ethernet-segment" not in render_configs(r)["iedub02-lf01"]
    assert clab_topology(r)["topology"]["nodes"]["h1"]["exec"][0].startswith("ip link add bond0")


def test_mlag_lab_access_handler_only_on_mlag_leaves():
    c = render_configs(build())
    assert "event-handler netlab-mlag-replies" in c["iedub02-lf01"]
    assert "event-handler netlab-mlag-replies" not in c["iedub02-sp01"]


def test_host_across_two_pairs_is_rejected():
    d = raw("design.yaml")
    d["links"] = [l for l in d["links"] if l != ["iedub02-lf02:eth10", "h1:eth2"]]
    d["links"].append(["iedub02-lf03:eth12", "h1:eth2"])
    with pytest.raises(EngineError, match="two leaves of one MLAG pair"):
        build(d)


def test_leaf_with_two_peers_is_rejected():
    d = raw("design.yaml")
    d["links"].append(["iedub02-lf02:eth9", "iedub02-lf03:eth9"])
    with pytest.raises(EngineError, match="an MLAG leaf has one peer"):
        build(d)


def test_mlag_needs_evpn_overlay():
    i = raw("intent.yaml")
    i["spec"]["overlay"] = {"type": "none", "dual_homing": "mlag"}
    i["spec"]["networks"] = [n | {"name": n["name"]} for t in i["spec"].pop("tenants") for n in t["networks"]]
    with pytest.raises(ValidationError):
        FabricIntent.model_validate(i)


def test_p2p_pool_too_small_for_peerings():
    i = raw("intent.yaml")
    i["spec"]["pools"]["p2p"] = "10.255.0.0/28"   # 8 /31: the fabric links fit, the peerings do not
    with pytest.raises(EngineError, match="MLAG peerings"):
        build(intent=i)


def test_default_stays_evpn_multihoming():
    i = raw("intent.yaml")
    del i["spec"]["overlay"]["dual_homing"]
    r = build(intent=copy.deepcopy(i))
    assert r.switches["iedub02-lf01"].mlag is None
    assert r.switches["iedub02-lf01"].port_channels[0].esi


def test_lint_accepts_shared_vtep_of_a_pair():
    from netlab.lint import lint
    assert lint(build()) == []
