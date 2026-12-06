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
OUTSIDE = ("iedub01-ef01", "iedub01-ef02", "iedub01-es01", "iedub01-es02", "iedub01-er01", "iedub01-er02", "isp-a", "isp-b")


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
    i["spec"]["campus"]["isps"] = {}
    i["spec"]["campus"].pop("edge_subnet")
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
    routing = lambda n: c[n].split("! netlab lab access\n")[0]  # noqa: E731
    for pe in ("mpls-a", "mpls-b"):
        assert "   network 10.96.0.0/16" in c[pe] and "0.0.0.0" not in routing(pe)
    assert "remote-as 64512" in wr and "remote-as 64513" in c["iedub01-wr02"]


def test_local_internet():
    c = render_configs(build(*raw()))
    ef = c["iedub01-ef01"]
    assert "   default-information originate" in ef and ef.count("remote-as 65201") == 2
    for er, isp, asn in (("iedub01-er01", "isp-a", 64601), ("iedub01-er02", "isp-b", 64602)):
        t = c[er]
        assert f"remote-as {asn}" in t and t.count("remote-as 65201") == 2 and t.count("next-hop-self") == 2
        assert "router ospf" not in t and "0.0.0.0" not in t.split("! netlab lab access\n")[0]
        assert "   network 0.0.0.0/0" in c[isp] and "ip address 198.51.100.1/32" in c[isp]


def test_every_route_map_is_defined():
    import re
    for d, i in (raw(), backhauled()):
        for n, t in render_configs(build(d, i)).items():
            used = set(re.findall(r"route-map (\S+)", "\n".join(l for l in t.splitlines() if "neighbor" in l or "redistribute" in l)))
            assert used <= set(re.findall(r"^route-map (\S+)", t, re.M)), n


def test_backhauled_internet():
    r = build(*backhauled())
    c = render_configs(r)
    assert "   default-information originate" in c["iedub01-wr01"]
    for pe in ("mpls-a", "mpls-b"):
        assert "   network 0.0.0.0/0" in c[pe] and "ip address 198.51.100.1/32" in c[pe]


def test_hosts():
    h1 = clab_topology(build(*raw()))["topology"]["nodes"]["h1"]["exec"]
    assert "ip addr add 10.65.0.101/23 dev eth1" in h1
    assert "ip route add 10.64.0.0/10 via 10.65.0.1" in h1 and "ip route add 198.51.100.1/32 via 10.65.0.1" in h1


def _repoint(d, a, new_b):
    for l in d["links"]:
        if l[0] == a:
            l[1] = new_b


def _drop_link(d, a, b):
    d["links"] = [l for l in d["links"] if not (l[0].startswith(a) and l[1].startswith(b))]


@pytest.mark.parametrize("change, message", [
    (lambda d, i: d["nodes"].pop("iedub01-cs02") and _drop_link(d, "", "iedub01-cs02"), "exactly two devices"),
    (lambda d, i: i["spec"]["campus"].update(internet="backhaul"), "remove the external firewall"),
    # true redundancy: never two WAN routers on one provider, or two external routers on one ISP
    (lambda d, i: _repoint(d, "iedub01-wr02:eth1", "mpls-a:eth2"), "both use mpls-a"),
    (lambda d, i: _repoint(d, "iedub01-er02:eth2", "isp-a:eth2"), "both use isp-a"),
    (lambda d, i: _drop_link(d, "iedub01-wr01:eth1", "mpls-a"), "exactly one MPLS provider"),
    (lambda d, i: [_drop_link(d, f"iedub01-es01:eth4{n}", "iedub01-es02") for n in (7, 8)], "edge VLAN trunk"),
    (lambda d, i: _drop_link(d, "iedub01-er02:eth1", "iedub01-es02"), "exactly one link to an external switch"),
    (lambda d, i: i["spec"]["campus"]["wan"]["providers"].pop("mpls-b"), "add it to wan.providers"),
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
    (lambda c: c["isps"].update({"isp-b": 64512}), "must all differ"),
    (lambda c: c.update(isps={}), "local internet needs isps"),
    (lambda c: c.pop("edge_subnet"), "local internet needs edge_subnet"),
    (lambda c: c.update(edge_vlan=10), "also a campus VLAN"),
    (lambda c: c.update(edge_subnet="10.65.0.0/29"), "overlaps"),
    (lambda c: c["access_ports"].update(vlan=77), "not one of the campus VLANs"),
    (lambda c: c.update(site_block="10.200.0.0/16", loopbacks="10.200.255.0/24", p2p="10.200.254.0/24", edge_subnet="10.200.253.0/29",
                        vlans=[{"id": 10, "name": "x", "subnet": "10.200.0.0/24"}], access_ports={"vlan": 10}),
     "inside the WAN summary"),
])
def test_intent_errors(patch, message):
    d, i = raw()
    patch(i["spec"]["campus"])
    with pytest.raises(ValueError, match=message):
        build(d, i)


def test_internet_edge():
    r = build(*raw())
    c = render_configs(r)
    es = c["iedub01-es01"]
    assert "ip routing" not in es and "   switchport access vlan 100" in es
    assert es.count("channel-group 1 mode active") == 2
    # ef01 is the primary: iBGP to both routers and the default into OSPF; ef02 only addressed and in OSPF
    assert c["iedub01-ef01"].count("remote-as 65201") == 2 and "default-information originate" in c["iedub01-ef01"]
    ef2 = c["iedub01-ef02"]
    assert "router bgp" not in ef2 and "default-information" not in ef2 and "router ospf 1" in ef2
    ips = {n: str(x.ip) for n in ("iedub01-ef01", "iedub01-ef02", "iedub01-er01", "iedub01-er02")
           for x in r.switches[n].routed if x.ip.network.prefixlen == 29}
    assert ips == {"iedub01-ef01": "10.65.253.1/29", "iedub01-ef02": "10.65.253.2/29",
                   "iedub01-er01": "10.65.253.3/29", "iedub01-er02": "10.65.253.4/29"}


def test_mlag_replies_let_in_on_the_core_only():
    c = render_configs(build(*raw()))
    for n in ("iedub01-cs01", "iedub01-cs02"):
        lab = c[n].split("! netlab lab access\n")[1]
        assert "event-handler netlab-mlag-replies" in lab and "for p in 4432 5541 50007; do" in lab
    assert "event-handler" not in c["iedub01-wr01"] and "event-handler" not in c["iedub01-as01"]
