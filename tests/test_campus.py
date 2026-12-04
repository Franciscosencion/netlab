"""Campus intent: collapsed core, MPLS WAN, local or backhauled internet."""
from pathlib import Path

import pytest
import yaml

from netlab.engine import EngineError, resolve
from netlab.lint import lint
from netlab.models import Design, FabricIntent
from netlab.render import clab_topology, render_configs

EX = Path(__file__).resolve().parent.parent / "examples" / "campus-iedub01"
GOLDEN = Path(__file__).resolve().parent / "golden" / "campus"
OUTSIDE = ("iedub01-ef01", "iedub01-er01")


def raw():
    return yaml.safe_load((EX / "design.yaml").read_text()), yaml.safe_load((EX / "intent.yaml").read_text())


def build(d, i):
    return resolve(Design.model_validate(d), FabricIntent.model_validate(i))


def backhauled():
    d, i = raw()
    for n in OUTSIDE:
        d["nodes"].pop(n)
    d["links"] = [l for l in d["links"] if not any(x.startswith(OUTSIDE) for x in l)]
    i["spec"]["campus"]["internet"] = "backhaul"
    return d, i


@pytest.mark.parametrize("dev", sorted(p.stem for p in GOLDEN.glob("*.cfg")))
def test_snapshot(dev):
    got = render_configs(build(*raw()))[dev].split("! netlab lab access\n")[0]
    assert got == (GOLDEN / f"{dev}.cfg").read_text()


def test_lint_clean_both_variants():
    assert lint(build(*raw())) == []
    assert lint(build(*backhauled())) == []


def test_core_pair():
    sw = build(*raw()).switches
    cs1, cs2 = sw["iedub01-cs01"], sw["iedub01-cs02"]
    assert cs1.mlag["peer"] == cs2.mlag["ip"].split("/")[0] and cs2.mlag["peer"] == cs1.mlag["ip"].split("/")[0]
    assert [str(v.ip) for v in cs1.vlans][:1] == ["10.65.0.2/23"] and str(cs2.vlans[0].ip) == "10.65.0.3/23"
    assert {v.vip for v in cs1.vlans} == {v.vip for v in cs2.vlans}
    assert [(l.id, l.mlag, l.members) for l in cs1.lags] == [
        (1000, None, ["Ethernet1", "Ethernet2"]), (1, 1, ["Ethernet3"]), (2, 2, ["Ethernet4"])]
    acc = sw["iedub01-as02"]
    assert acc.lags[0].members == ["Ethernet49", "Ethernet50"] and [u.name for u in acc.user_ports] == ["Ethernet1"]


def test_wan_routing():
    c = render_configs(build(*raw()))
    wr = c["iedub01-wr01"]
    # summary from the WAN into OSPF, the site to the WAN as one summary, iBGP between the routers
    assert "   summary-address 10.64.0.0/10" in wr and "   aggregate-address 10.65.0.0/16 summary-only" in wr
    assert "route-map RM-SITE-SUMMARY-OUT out" in wr and "update-source Loopback0" in wr
    assert "default-information originate" not in wr  # local internet: the firewall originates it
    assert "   network 10.96.0.0/16" in c["mpls-pe"] and "0.0.0.0" not in c["mpls-pe"]


def test_local_internet():
    c = render_configs(build(*raw()))
    assert "   default-information originate" in c["iedub01-ef01"]
    assert "neighbor 10.65.254.1 remote-as 65201" in c["iedub01-ef01"]
    er = c["iedub01-er01"]
    assert "   network 0.0.0.0/0" in er and "ip address 198.51.100.1/32" in er
    assert "router ospf" not in er


def test_backhauled_internet():
    r = build(*backhauled())
    c = render_configs(r)
    assert "   default-information originate" in c["iedub01-wr01"]
    assert "   network 0.0.0.0/0" in c["mpls-pe"] and "ip address 198.51.100.1/32" in c["mpls-pe"]


def test_hosts():
    h1 = clab_topology(build(*raw()))["topology"]["nodes"]["h1"]["exec"]
    assert "ip addr add 10.65.0.101/23 dev eth1" in h1
    assert "ip route add 10.64.0.0/10 via 10.65.0.1" in h1 and "ip route add 198.51.100.1/32 via 10.65.0.1" in h1


def _drop_link(d, a, b):
    d["links"] = [l for l in d["links"] if not (l[0].startswith(a) and l[1].startswith(b))]


@pytest.mark.parametrize("change, message", [
    (lambda d, i: d["nodes"].pop("iedub01-cs02") and _drop_link(d, "", "iedub01-cs02"), "exactly two devices"),
    (lambda d, i: i["spec"]["campus"].update(internet="backhaul"), "remove the external firewall"),
    (lambda d, i: d["nodes"].pop("mpls-pe") and [_drop_link(d, f"iedub01-wr0{n}", "mpls-pe") for n in (1, 2)], "MPLS provider"),
    (lambda d, i: _drop_link(d, "iedub01-as01:eth50", "iedub01-cs02"), "uplink to both core switches"),
    (lambda d, i: [_drop_link(d, "iedub01-cs01:eth1", "iedub01-cs02"), _drop_link(d, "iedub01-cs01:eth2", "iedub01-cs02")], "MLAG peer-link"),
])
def test_design_errors(change, message):
    d, i = raw()
    d["naming"] = "free"
    change(d, i)
    with pytest.raises((EngineError, ValueError), match=message):
        build(d, i)


@pytest.mark.parametrize("patch, message", [
    (lambda c: c.update(p2p="10.70.0.0/24"), "outside site_block"),
    (lambda c: c.update(loopbacks="10.65.0.0/24"), "overlaps"),
    (lambda c: c.update(internet_asn=65101), "must all differ"),
    (lambda c: c["access_ports"].update(vlan=77), "not one of the campus VLANs"),
    (lambda c: c.update(site_block="10.200.0.0/16", loopbacks="10.200.255.0/24", p2p="10.200.254.0/24",
                        vlans=[{"id": 10, "name": "x", "subnet": "10.200.0.0/24"}], access_ports={"vlan": 10}),
     "inside the WAN summary"),
])
def test_intent_errors(patch, message):
    d, i = raw()
    patch(i["spec"]["campus"])
    with pytest.raises(ValueError, match=message):
        build(d, i)
