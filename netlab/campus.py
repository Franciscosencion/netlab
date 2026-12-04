"""Campus intent: design + campus section -> per-device models for a single-building campus.

Collapsed core:
  - the two core switches form an MLAG pair (peer-link from the links between them) and are the
    anycast gateway (VARP) of every VLAN: virtual address = host 1, core 1 = host 2, core 2 = host 3
  - each access switch has one LACP port-channel to both cores (an MLAG on the core side)
  - OSPF area 0 on every routed link, the cores' L3 peering VLAN and all loopbacks
WAN (always): the WAN routers peer eBGP with the MPLS provider, iBGP with each other over their
  loopbacks. BGP -> OSPF as one summary (wan.summary); OSPF -> BGP as one summary (site_block).
Internet:
  local     external firewall: OSPF to the core, iBGP to the external router, which sends it a
            default route; the firewall puts the default into OSPF (type 5 external)
  backhaul  no firewall or external router: the default comes from the WAN and the WAN routers
            put it into OSPF
Lab only: each provider router announces wan.lab_prefixes (and, backhauled, the default and the
internet test address); each ISP router announces the default and holds the internet test address.
Every WAN router has its own provider and every external router its own ISP.
"""
from __future__ import annotations

import re
from ipaddress import IPv4Address, IPv4Interface, IPv4Network

from pydantic import BaseModel

from .engine import Allocations, BgpNeighbor, EngineError, HostModel, Interface, Result, natural
from .models import CampusIntent, Design, FabricIntent
from .platforms import PLATFORMS

PEER_LINK = 1000  # core pair's peer-link Port-Channel
MLAG_VLAN, L3_VLAN = 4094, 4093


class RoutedIf(BaseModel):
    name: str
    ip: IPv4Interface
    description: str
    ospf: bool = False


class Lag(BaseModel):
    id: int
    description: str
    members: list[str]  # native names
    mlag: int | None = None  # core side of an access uplink


class CampusVlanModel(BaseModel):
    id: int
    name: str
    ip: IPv4Interface | None = None  # core switch SVI
    vip: str | None = None  # anycast gateway


class CampusDevice(BaseModel):
    template: str = "campus"
    name: str
    platform: str
    role: str
    kind: str  # core | access | wan-router | firewall | internet-router | provider | isp
    router_id: str = ""
    site_name: str
    domain_name: str
    mgmt_vrf: str
    ntp_servers: list[str]
    syslog_servers: list[str]
    dns_servers: list[str]
    loopback: IPv4Interface | None = None
    vlans: list[CampusVlanModel] = []
    vlan_list: str = ""
    virtual_mac: str = ""
    routed: list[RoutedIf] = []
    lags: list[Lag] = []
    user_ports: list[Interface] = []
    data_vlan: int | None = None
    voice_vlan: int | None = None
    mlag: dict | None = None  # core pair: domain, peer address, own L3 peering address
    ospf: bool = False
    default_originate: bool = False
    bgp_asn: int | None = None
    bgp: list[dict] = []  # neighbor ip, asn, description, extras
    summary_into_ospf: str | None = None
    site_block: str = ""
    aggregate: bool = False  # OSPF -> BGP as one summary of the site
    out_policy: bool = False  # only the site summary to the WAN or the internet router
    announce: list[dict] = []  # provider / internet router: prefixes with a Null0 route
    test_loopbacks: list[dict] = []
    # what render and lint expect of every switch
    asn: int = 0
    interfaces: list[Interface] = []
    bgp_neighbors: list[BgpNeighbor] = []
    evpn_neighbors: list = []
    internet: bool = False
    mgmt_gateway: str = "172.20.20.1"


def _number(name: str) -> int:
    m = re.search(r"(\d+)$", name)
    if not m:
        raise EngineError(f"{name}: a campus device name must end in its number (cs01, as02)")
    return int(m.group(1))


def _nth(subnet: IPv4Network, n: int) -> IPv4Interface:
    if not 1 <= n <= subnet.num_addresses - 2:
        raise EngineError(f"host {n} is not a usable address in {subnet}")
    return IPv4Interface(f"{subnet.network_address + n}/{subnet.prefixlen}")


class _P2P:
    def __init__(self, pool: IPv4Network):
        self.nets = pool.subnets(new_prefix=31)
        self.pool = pool

    def take(self) -> tuple[IPv4Interface, IPv4Interface]:
        try:
            net = next(self.nets)
        except StopIteration:
            raise EngineError(f"p2p pool {self.pool} is too small for the routed links") from None
        return IPv4Interface(f"{net.network_address}/31"), IPv4Interface(f"{net.network_address + 1}/31")


def resolve_campus(design: Design, intent: FabricIntent) -> Result:
    c: CampusIntent = intent.spec.campus  # type: ignore[assignment]
    kinds = {c.core_role: "core", c.access_role: "access", c.wan_router_role: "wan-router",
             c.firewall_role: "firewall", c.internet_router_role: "internet-router",
             c.external_switch_role: "external-switch", c.provider_role: "provider", c.isp_role: "isp"}
    by_kind: dict[str, list[str]] = {k: [] for k in kinds.values()}
    for n in sorted(design.nodes, key=natural):
        nd = design.nodes[n]
        if nd.role in kinds:
            if nd.platform != "ceos":
                raise EngineError(f"{n}: campus configs are generated for cEOS only")
            by_kind[kinds[nd.role]].append(n)
    hosts = {n for n, nd in design.nodes.items() if nd.platform == "linux"}
    kind_of = {n: k for k, ns in by_kind.items() for n in ns}

    if len(by_kind["core"]) != 2:
        raise EngineError(f"a collapsed core needs exactly two devices with role {c.core_role!r} (an MLAG pair)")
    if not by_kind["wan-router"]:
        raise EngineError(f"a campus needs at least one device with role {c.wan_router_role!r}")
    if c.internet == "local":
        for k, role in (("firewall", c.firewall_role), ("internet-router", c.internet_router_role),
                        ("external-switch", c.external_switch_role)):
            if not by_kind[k]:
                raise EngineError(f"local internet needs at least one device with role {role!r}")
    if c.internet == "backhaul" and any(by_kind[k] for k in ("firewall", "internet-router", "isp", "external-switch")):
        raise EngineError("internet is backhauled: remove the external firewalls, switches, routers and ISPs, or set internet: local")
    for kind, table, what in (("provider", c.wan.providers, "wan.providers"), ("isp", c.isps, "isps")):
        for n in by_kind[kind]:
            if n not in table:
                raise EngineError(f"{n}: add it to {what} with its ASN")
        for n in table:
            if n not in by_kind[kind]:
                raise EngineError(f"{what}: {n} is not a device with role {kind!r} in the design")

    # links between campus devices, from each side
    peers: dict[str, list[tuple[str, str, str]]] = {n: [] for n in design.nodes}  # me -> (my iface, peer, peer iface)
    for link in design.links:
        peers[link.a.node].append((link.a.iface, link.b.node, link.b.iface))
        peers[link.b.node].append((link.b.iface, link.a.node, link.a.iface))
    native = lambda n, i: PLATFORMS[design.nodes[n].platform].native_iface(i)  # noqa: E731

    # true redundancy: every edge router on its own upstream, never two on the same one
    for edge, up, what in (("wan-router", "provider", "MPLS provider"), ("internet-router", "isp", "ISP")):
        upstream = {}
        for n in by_kind[edge]:
            ups = sorted({p for _, p, _ in peers[n] if kind_of.get(p) == up})
            if len(ups) != 1:
                raise EngineError(f"{n} needs a link to exactly one {what} router, found {len(ups)}")
            if ups[0] in upstream.values():
                other = next(k for k, v in upstream.items() if v == ups[0])
                raise EngineError(f"{n} and {other} both use {ups[0]}: give each its own {what} for redundancy")
            upstream[n] = ups[0]
    # internet edge: every firewall and external router on exactly one external switch; the
    # external switches joined by their trunk, so the edge VLAN is one segment
    ers, efs, ess = by_kind["internet-router"], by_kind["firewall"], by_kind["external-switch"]
    edge_port: dict[str, tuple[str, str, str]] = {}
    for n in efs + ers:
        on = [(i, p, pi) for i, p, pi in peers[n] if p in ess]
        if len(on) != 1:
            raise EngineError(f"{n} needs exactly one link to an external switch, found {len(on)}")
        edge_port[n] = on[0]
    for n in ess:
        for m in ess:
            if m != n and not any(p == m for _, p, _ in peers[n]):
                raise EngineError(f"{n} and {m} need links between them for the edge VLAN trunk")
    sort_if = lambda n: (lambda t: PLATFORMS[design.nodes[n].platform].iface_sort_key(t[0]))  # noqa: E731

    # loopbacks: cores, WAN routers, firewall, internet router (the provider has none)
    lo_hosts = c.loopbacks.hosts()
    loop: dict[str, IPv4Interface] = {}
    for k in ("core", "wan-router", "firewall", "internet-router"):
        for n in by_kind[k]:
            try:
                loop[n] = IPv4Interface(f"{next(lo_hosts)}/32")
            except StopIteration:
                raise EngineError(f"loopback pool {c.loopbacks} is too small") from None

    # routed links get a /31 each, in link order; then the core pair's two peering VLANs
    routed_kinds = {("core", "wan-router"), ("core", "firewall"), ("wan-router", "provider"),
                    ("internet-router", "isp")}
    p2p = _P2P(c.p2p)
    routed: dict[str, list[RoutedIf]] = {n: [] for n in kind_of}
    bgp: dict[str, list[dict]] = {n: [] for n in kind_of}
    alloc = Allocations()
    for link in sorted(design.links, key=lambda l: (natural(l.a.node), l.a.iface, natural(l.b.node))):
        a, b = link.a, link.b
        ka, kb = kind_of.get(a.node), kind_of.get(b.node)
        if (ka, kb) not in routed_kinds and (kb, ka) not in routed_kinds:
            continue
        ipa, ipb = p2p.take()
        alloc.p2p[f"{a}--{b}"] = {a.node: ipa, b.node: ipb}
        for me, ip, peer, other_ip in ((a, ipa, b, ipb), (b, ipb, a, ipa)):
            km, kp = kind_of[me.node], kind_of[peer.node]
            ospf = {km, kp} <= {"core", "wan-router", "firewall"}
            routed[me.node].append(RoutedIf(name=native(me.node, me.iface), ip=ip, ospf=ospf,
                                            description=f"to {peer.node} {peer.iface}"))
            other = str(other_ip.ip)
            if {km, kp} == {"wan-router", "provider"}:
                up = kp == "provider"
                bgp[me.node].append({"ip": other, "asn": c.wan.providers[peer.node] if up else c.asn,
                                     "peer": peer.node, "out_policy": up,
                                     "description": f"{peer.node} {'MPLS provider' if up else 'customer'}"})
            if {km, kp} == {"internet-router", "isp"}:
                up = kp == "isp"
                bgp[me.node].append({"ip": other, "asn": c.isps[peer.node] if up else c.internet_asn,
                                     "peer": peer.node, "out_policy": up,
                                     "description": f"{peer.node} {'ISP' if up else 'customer'}"})
    # the edge segment: routed ports of the firewalls and external routers in one subnet; iBGP
    # between the external routers and from each to the primary firewall (the first), the routers
    # with next-hop-self since their ISP links are not known inside
    if efs:
        hosts_it = c.edge_subnet.hosts()  # type: ignore[union-attr]
        edge_ip: dict[str, IPv4Interface] = {}
        for n in efs + ers:
            try:
                edge_ip[n] = IPv4Interface(f"{next(hosts_it)}/{c.edge_subnet.prefixlen}")  # type: ignore[union-attr]
            except StopIteration:
                raise EngineError(f"edge_subnet {c.edge_subnet} is too small for the firewalls and routers") from None
            i, p, pi = edge_port[n]
            routed[n].append(RoutedIf(name=native(n, i), ip=edge_ip[n],
                                      description=f"to {p} {pi} (internet edge, VLAN {c.edge_vlan})"))
        primary = efs[0]
        for n in ers:
            for m in [primary] + [x for x in ers if x != n]:
                bgp[n].append({"ip": str(edge_ip[m].ip), "asn": c.internet_asn, "peer": m, "next_hop_self": True,
                               "out_policy": False,
                               "description": f"{m} {'primary firewall' if m == primary else 'internet router'}"})
            bgp[primary].append({"ip": str(edge_ip[n].ip), "asn": c.internet_asn, "peer": n, "out_policy": True,
                                 "description": f"{n} internet router"})
    for n, rs in routed.items():
        rs.sort(key=lambda r: PLATFORMS[design.nodes[n].platform].iface_sort_key(r.name.replace("Ethernet", "eth")))
    core1, core2 = by_kind["core"]
    mlag_ips, l3_ips = p2p.take(), p2p.take()
    alloc.p2p[f"{core1}--{core2} vlan{MLAG_VLAN}"] = {core1: mlag_ips[0], core2: mlag_ips[1]}
    alloc.p2p[f"{core1}--{core2} vlan{L3_VLAN}"] = {core1: l3_ips[0], core2: l3_ips[1]}
    for n, ip in loop.items():
        alloc.loopbacks[n] = ip

    # iBGP between the WAN routers, over their loopbacks
    wrs = by_kind["wan-router"]
    for n in wrs:
        for m in wrs:
            if m != n:
                bgp[n].append({"ip": str(loop[m].ip), "asn": c.asn, "peer": m, "description": f"{m} campus",
                               "update_source": "Loopback0", "next_hop_self": True, "out_policy": False})

    common = dict(site_name=c.site_name, domain_name=c.domain_name, mgmt_vrf=c.mgmt_vrf,
                  ntp_servers=[str(x) for x in c.ntp_servers], syslog_servers=[str(x) for x in c.syslog_servers],
                  dns_servers=[str(x) for x in c.dns_servers], site_block=str(c.site_block))
    vlan_list = ",".join(str(v.id) for v in c.vlans)
    devices: dict[str, CampusDevice] = {}

    def make(n: str, kind: str, **kw) -> CampusDevice:
        nd = design.nodes[n]
        kw.setdefault("router_id", str(loop[n].ip) if n in loop else "")
        dev = CampusDevice(name=n, platform=nd.platform, role=nd.role, kind=kind, internet=nd.internet,
                           mgmt_gateway=str(design.mgmt_gateway), loopback=loop.get(n),
                           routed=routed.get(n, []), **common, **kw)
        ifs = [Interface(name=r.name, clab_name=r.name, ip=r.ip, kind="fabric") for r in dev.routed]
        if dev.loopback:
            ifs.append(Interface(name="Loopback0", clab_name="lo0", ip=dev.loopback, kind="loopback"))
        dev.interfaces = ifs + dev.interfaces
        dev.bgp_neighbors = [BgpNeighbor(ip=x["ip"], asn=x["asn"], peer_node=x["peer"]) for x in dev.bgp]
        devices[n] = dev
        return dev

    # core pair
    for idx, n in enumerate((core1, core2)):
        me_ips, other = (mlag_ips[idx], l3_ips[idx]), 1 - idx
        peer_link = [native(n, i) for i, p, _ in sorted(peers[n], key=sort_if(n)) if p == (core2 if idx == 0 else core1)]
        if not peer_link:
            raise EngineError(f"{core1} and {core2} need at least one link between them for the MLAG peer-link")
        lags = [Lag(id=PEER_LINK, description="MLAG peer-link", members=peer_link)]
        for acc in by_kind["access"]:
            members = [native(n, i) for i, p, _ in sorted(peers[n], key=sort_if(n)) if p == acc]
            if not members:
                raise EngineError(f"{acc} needs an uplink to both core switches ({n} has none)")
            num = _number(acc)
            lags.append(Lag(id=num, mlag=num, description=f"to {acc}", members=members))
        vlans = [CampusVlanModel(id=v.id, name=v.name, ip=_nth(v.subnet, 2 + idx), vip=str(_nth(v.subnet, 1).ip))
                 for v in c.vlans]
        svis = [Interface(name=f"Vlan{v.id}", clab_name=f"vlan{v.id}", ip=v.ip, kind="svi") for v in vlans]
        svis += [Interface(name=f"Vlan{MLAG_VLAN}", clab_name="mlag", ip=me_ips[0], kind="svi"),
                 Interface(name=f"Vlan{L3_VLAN}", clab_name="l3peer", ip=me_ips[1], kind="svi")]
        make(n, "core", vlans=vlans, vlan_list=vlan_list, virtual_mac=c.virtual_mac, lags=lags, ospf=True,
             interfaces=svis,
             mlag={"domain": f"{n.rsplit('-', 1)[0]}-core", "peer": str(mlag_ips[other].ip),
                   "ip": str(mlag_ips[idx]), "l3_ip": str(l3_ips[idx]), "peer_name": core2 if idx == 0 else core1})

    # access switches
    for n in by_kind["access"]:
        uplinks, users = [], []
        for i, p, pi in sorted(peers[n], key=sort_if(n)):
            if p in (core1, core2):
                uplinks.append(native(n, i))
            elif p in hosts:
                users.append(Interface(name=native(n, i), clab_name=i, kind="user", description="user access",
                                       peer=f"{p}:{pi}"))
        ups = {p for _, p, _ in peers[n] if p in (core1, core2)}
        if ups != {core1, core2}:
            raise EngineError(f"{n} needs an uplink to both core switches")
        make(n, "access", vlans=[CampusVlanModel(id=v.id, name=v.name) for v in c.vlans], vlan_list=vlan_list,
             lags=[Lag(id=1, description=f"to {core1} and {core2}", members=uplinks)],
             user_ports=users, data_vlan=c.access_ports.vlan, voice_vlan=c.access_ports.voice_vlan)

    backhaul = c.internet == "backhaul"
    for n in wrs:
        make(n, "wan-router", ospf=True, default_originate=backhaul, bgp_asn=c.asn, bgp=bgp[n],
             summary_into_ospf=str(c.wan.summary), aggregate=True, out_policy=True, asn=c.asn)
    for idx, n in enumerate(efs):
        if idx == 0:  # primary: iBGP to the external routers, the default into OSPF
            make(n, "firewall", ospf=True, default_originate=True, bgp_asn=c.internet_asn, bgp=bgp[n],
                 aggregate=True, out_policy=True, asn=c.internet_asn)
        else:  # the rest of the pair: addressed and in OSPF, no BGP (conceptual standby)
            make(n, "firewall", ospf=True)
    for n in ess:
        lags, edge = [], []
        for i, p, pi in sorted(peers[n], key=sort_if(n)):
            if p in ess:
                lags.append(native(n, i))
            elif p in efs + ers:
                edge.append(Interface(name=native(n, i), clab_name=i, kind="edge", description=f"to {p} {pi}"))
        make(n, "external-switch", vlans=[CampusVlanModel(id=c.edge_vlan, name="internet-edge")],
             vlan_list=str(c.edge_vlan), data_vlan=c.edge_vlan, user_ports=edge,
             lags=[Lag(id=1, description=f"to {', '.join(x for x in ess if x != n)}", members=lags)] if lags else [])
    test = {"name": "Loopback100", "ip": f"{c.internet_test_address}/32", "description": "internet test address (lab)"}
    for n in by_kind["internet-router"]:
        make(n, "internet-router", bgp_asn=c.internet_asn, bgp=bgp[n], asn=c.internet_asn)

    # lab stand-ins: their router id is their first link address; their loopbacks repeat on every
    # provider or ISP (the same DC prefix, the same internet), so lint does not see them
    def stand_in(n: str, kind: str, asn: int, announce: list[str], loops: list[dict]):
        rid = str(min(r.ip.ip for r in routed[n]))
        make(n, kind, bgp_asn=asn, bgp=bgp[n], asn=asn, router_id=rid,
             announce=[{"prefix": a} for a in announce], test_loopbacks=loops)

    lab = [{"name": f"Loopback{11 + i}", "ip": f"{_nth(p, 1).ip}/32", "description": f"lab prefix {p}"}
           for i, p in enumerate(c.wan.lab_prefixes)]
    for n in by_kind["provider"]:
        stand_in(n, "provider", c.wan.providers[n],
                 [str(p) for p in c.wan.lab_prefixes] + (["0.0.0.0/0"] if backhaul else []),
                 lab + ([test] if backhaul else []))
    for n in by_kind["isp"]:
        stand_in(n, "isp", c.isps[n], ["0.0.0.0/0"], [test])

    # hosts: address in their VLAN, the anycast gateway for the rest of the site
    by_name = {v.name: v for v in c.vlans}
    host_models: dict[str, HostModel] = {}
    for att in intent.spec.attachments:
        if att.host not in hosts:
            raise EngineError(f"attachment {att.host}: not a Linux host in the design")
        v = by_name[att.network]
        if att.ip.network != v.subnet:
            raise EngineError(f"attachment {att.host}: {att.ip} is not in {v.subnet}")
        gw = _nth(v.subnet, 1).ip
        if att.ip.ip in (gw, _nth(v.subnet, 2).ip, _nth(v.subnet, 3).ip):
            raise EngineError(f"attachment {att.host}: {att.ip.ip} belongs to the gateway or a core switch")
        routes = [c.wan.summary] + ([IPv4Network(f"{c.internet_test_address}/32")])
        host_models[att.host] = HostModel(name=att.host, iface="eth1", ip=att.ip, gateway=str(gw), routes=routes)

    alloc.asns = {n: d.asn for n, d in devices.items() if d.asn}
    return Result(design=design, intent=intent, allocations=alloc, switches=devices,  # type: ignore[arg-type]
                  hosts=host_models)
