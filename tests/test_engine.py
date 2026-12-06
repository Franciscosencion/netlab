from __future__ import annotations

import copy
import random
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from netlab.cli import main
from netlab.engine import EngineError, resolve
from netlab.lint import lint
from netlab.models import Design, FabricIntent
from netlab.render import NO_INTERNET, clab_topology, fabric_default, render_configs

ROOT = Path(__file__).resolve().parents[1]
PHASE0 = ROOT / "examples" / "phase0"
GOLDEN = Path(__file__).parent / "golden" / "phase0"


def raw(name: str) -> dict:
    return yaml.safe_load((PHASE0 / name).read_text())


def build(design: dict, intent: dict):
    # engine tests use names of their own (leaf12, border1); naming has its own tests
    return resolve(Design.model_validate({**design, "naming": "free"}), FabricIntent.model_validate(intent))


# ---------------------------------------------------------------- golden


@pytest.mark.parametrize("node", ["iedub02-sp01", "iedub02-sp02", "iedub02-lf01", "iedub02-lf02"])
def test_phase0_configs_match_proven_lab(node):
    """Rendered configs must equal the hand-written configs that passed Phase 0."""
    configs = render_configs(build(raw("design.yaml"), raw("intent.yaml")))
    assert configs[node] == (GOLDEN / f"{node}.cfg").read_text()


def test_phase0_lint_clean():
    assert lint(build(raw("design.yaml"), raw("intent.yaml"))) == []


def test_input_order_does_not_change_output():
    base = render_configs(build(raw("design.yaml"), raw("intent.yaml")))
    rng = random.Random(7)
    for _ in range(5):
        d = raw("design.yaml")
        items = list(d["nodes"].items())
        rng.shuffle(items)
        d["nodes"] = dict(items)
        rng.shuffle(d["links"])
        d["links"] = [list(reversed(l)) if rng.random() < 0.5 else l for l in d["links"]]
        assert render_configs(build(d, raw("intent.yaml"))) == base


def test_hosts_get_address_and_routes():
    topo = clab_topology(build(raw("design.yaml"), raw("intent.yaml")))
    assert topo["topology"]["nodes"]["h1"]["exec"] == [
        "ip addr add 192.168.10.11/24 dev eth1",
        "ip route add 192.168.20.0/24 via 192.168.10.1",
        "ip route add 10.0.0.0/24 via 192.168.10.1",
        fabric_default("192.168.10.1", "eth1"),
    ]


def test_image_override_for_registry():
    topo = clab_topology(
        build(raw("design.yaml"), raw("intent.yaml")),
        {"ceos": "kind-registry:5000/ceos:4.36.3.2M"},
    )
    assert topo["topology"]["nodes"]["iedub02-lf01"]["image"] == "kind-registry:5000/ceos:4.36.3.2M"
    assert topo["topology"]["nodes"]["h1"]["image"] == "kind-registry:5000/netlab-host:1.0"


# ---------------------------------------------------------------- bigger fabric


def leaf_spine(spines: int, leaves: int) -> tuple[dict, dict]:
    d = raw("design.yaml")
    d["metadata"]["name"] = "big"
    d["nodes"] = {f"spine{s}": {"platform": "ceos", "role": "spine"} for s in range(1, spines + 1)}
    d["nodes"].update({f"leaf{l}": {"platform": "ceos", "role": "leaf"} for l in range(1, leaves + 1)})
    d["links"] = [
        [f"spine{s}:eth{l}", f"leaf{l}:eth{s}"]
        for s in range(1, spines + 1)
        for l in range(1, leaves + 1)
    ]
    i = raw("intent.yaml")
    i["metadata"]["name"] = "big"
    i["spec"]["design"] = "big"
    i["spec"]["networks"], i["spec"]["attachments"] = [], []
    return d, i


def test_four_spines_twelve_leaves():
    d, i = leaf_spine(4, 12)
    result = build(d, i)
    assert lint(result) == []
    assert len(result.allocations.p2p) == 48
    assert result.switches["leaf12"].asn == 65112
    assert len(result.switches["spine4"].bgp_neighbors) == 12


def test_p2p_pool_exhaustion():
    d, i = leaf_spine(4, 12)
    i["spec"]["pools"]["p2p"] = "10.255.0.0/27"  # 16 x /31, need 48
    with pytest.raises(EngineError, match="p2p pool"):
        build(d, i)


def test_asn_range_exhaustion():
    d, i = leaf_spine(2, 4)
    i["spec"]["pools"]["asn"]["leaf"] = "65101-65103"
    with pytest.raises(EngineError, match="ASN range"):
        build(d, i)


# ---------------------------------------------------------------- input errors


def test_unknown_node_in_link():
    d = raw("design.yaml")
    d["links"].append(["iedub02-sp01:eth3", "leaf9:eth1"])
    with pytest.raises(ValidationError, match="unknown node"):
        Design.model_validate(d)


def test_port_used_twice():
    d = raw("design.yaml")
    d["links"].append(["iedub02-sp01:eth1", "iedub02-lf02:eth3"])
    with pytest.raises(ValidationError, match="more than one link"):
        Design.model_validate(d)


def test_bad_interface_name_for_platform():
    d = raw("design.yaml")
    d["links"][0] = ["iedub02-sp01:Ethernet1", "iedub02-lf01:eth1"]
    with pytest.raises(ValidationError, match="interface name not valid"):
        Design.model_validate(d)


def test_attachment_outside_network():
    i = raw("intent.yaml")
    i["spec"]["attachments"][0]["ip"] = "192.168.99.11/24"
    with pytest.raises(ValidationError, match="is not in"):
        FabricIntent.model_validate(i)


def test_role_without_asn():
    d = raw("design.yaml")
    d["nodes"]["border1"] = {"platform": "ceos", "role": "border"}
    with pytest.raises(EngineError, match="role 'border'"):
        build(d, raw("intent.yaml"))


def test_intent_for_other_design():
    i = raw("intent.yaml")
    i["spec"]["design"] = "other"
    with pytest.raises(EngineError, match="targets design"):
        build(raw("design.yaml"), i)


def test_xrd_not_rendered_yet():
    d = raw("design.yaml")
    d["nodes"]["iedub02-sp02"] = {"platform": "xrd", "role": "spine"}
    d["links"] = [l for l in d["links"] if not l[0].startswith("iedub02-sp02")]
    with pytest.raises(EngineError, match="no config templates for xrd"):
        build(d, raw("intent.yaml"))


def test_lint_catches_broken_session():
    result = build(raw("design.yaml"), raw("intent.yaml"))
    broken = copy.deepcopy(result)
    broken.switches["iedub02-sp01"].bgp_neighbors[0].asn = 64999
    assert any("remote-as 64999" in p for p in lint(broken))


# ---------------------------------------------------------------- cli


def test_cli_render(tmp_path):
    rc = main(["render", str(PHASE0), "-o", str(tmp_path), "--image", "ceos=reg:5000/ceos:x"])
    assert rc == 0
    topo = yaml.safe_load((tmp_path / "phase0.clab.yml").read_text())
    assert topo["topology"]["nodes"]["iedub02-sp01"]["image"] == "reg:5000/ceos:x"
    assert (tmp_path / "configs" / "iedub02-lf02.cfg").read_text() == (GOLDEN / "iedub02-lf02.cfg").read_text()
