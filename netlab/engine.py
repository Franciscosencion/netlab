"""Intent engine: design + intent -> allocations -> per-device models.

No I/O here. Everything is deterministic: the same inputs always produce the same
addresses and ASNs, because every allocation walks nodes and links in sorted order.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from ipaddress import IPv4Interface, IPv4Network

from pydantic import BaseModel

from .models import Design, Endpoint, FabricIntent, Link
from .platforms import PLATFORMS


class EngineError(ValueError):
    """Input is valid on its own but design and intent do not fit together."""


# ---------------------------------------------------------------- device models


class Interface(BaseModel):
    name: str  # native NOS name
    clab_name: str
    ip: IPv4Interface | None = None
    mtu: int | None = None
    kind: str  # loopback | fabric | access (routed) | access-l2 (VLAN access port)
    vlan: int | None = None
    description: str | None = None
    channel_group: int | None = None  # member of Port-Channel <n>
    vrf: str | None = None  # loopbacks in a tenant VRF
    peer: str | None = None  # "node:iface" at the far end


class PortChannel(BaseModel):
    """Towards one dual-homed host: an all-active EVPN Ethernet Segment, or an MLAG."""
    id: int
    vlan: int
    description: str
    esi: str | None = None  # 0000:0000:0000:0000:0010 (EVPN multihoming)
    es_import_rt: str | None = None  # 00:00:00:00:00:10
    lacp_system_id: str | None = None  # 0000.0000.0010
    mlag: int | None = None  # MLAG id (MLAG leaf pairs)
    members: list[str]  # native member interface names on this switch


class MlagPeering(BaseModel):
    """One leaf of an MLAG pair: peer-link, the MLAG session (VLAN 4094) and an iBGP underlay
    session to the peer (VLAN 4093)."""
    domain: str
    peer: str  # the other leaf
    peer_link: list[str]  # native member names, Port-Channel1000
    ip: IPv4Interface  # Vlan4094
    peer_ip: str
    l3_ip: IPv4Interface  # Vlan4093
    l3_peer_ip: str


class Vlan(BaseModel):
    vlan: int
    name: str
    l2vni: int
    vrf: str
    gateway: IPv4Interface  # anycast gateway, same on every VTEP
    mcast_group: str | None = None  # Layer 2 EVPN multicast: underlay SSM group


class Vrf(BaseModel):
    name: str
    l3vni: int
    mcast_group: str | None = None  # OISM: underlay SSM group of the VRF (vxlan vrf ... multicast group)
    mcast_loopback: str | None = None  # OISM: pim/igmp local-interface of the VRF's SVIs


class BgpNeighbor(BaseModel):
    ip: str
    asn: int
    peer_node: str


class SwitchModel(BaseModel):
    name: str
    platform: str
    role: str
    asn: int
    router_id: str
    loopback: IPv4Interface
    interfaces: list[Interface]
    bgp_neighbors: list[BgpNeighbor]  # underlay
    advertise: list[IPv4Network]
    maximum_paths: int
    overlay: str = "none"
    evpn_neighbors: list[BgpNeighbor] = []
    route_server: bool = False
    vtep: IPv4Interface | None = None
    vlans: list[Vlan] = []
    vrfs: list[Vrf] = []
    anycast_mac: str | None = None
    port_channels: list[PortChannel] = []
    mlag: MlagPeering | None = None
    mlag_vtep: IPv4Interface | None = None  # shared VTEP (Loopback2) of an EVPN multicast MLAG pair
    multicast: bool = False  # PIM sparse mode on the fabric links (Layer 2 EVPN multicast)
    igmp_querier: str | None = None  # IGMP snooping querier address on a VTEP
    internet: bool = False
    mgmt_gateway: str = "172.20.20.1"


class HostModel(BaseModel):
    name: str
    iface: str  # eth1, or bond0 when multihomed
    ip: IPv4Interface
    gateway: str
    routes: list[IPv4Network]
    members: list[str] = []  # bond0 member links (LACP)
    multicast: bool = False  # route 224.0.0.0/4 out of the fabric interface (sends and IGMP joins)


def es_identity(lag_id: int) -> dict:
    """ESI, ES-import RT and LACP system-id that read as the Port-Channel number."""
    n = f"{lag_id:04d}"
    return {
        "esi": f"0000:0000:0000:0000:{n}",
        "es_import_rt": f"00:00:00:00:{n[:2]}:{n[2:]}",
        "lacp_system_id": f"0000.0000.{n}",
    }


@dataclass
class Allocations:
    loopbacks: dict[str, IPv4Interface] = field(default_factory=dict)
    vteps: dict[str, IPv4Interface] = field(default_factory=dict)
    mlag_vteps: dict[str, IPv4Interface] = field(default_factory=dict)  # shared, EVPN multicast pairs
    asns: dict[str, int] = field(default_factory=dict)
    p2p: dict[str, dict[str, IPv4Interface]] = field(default_factory=dict)  # link id -> node -> ip
    mlag: dict[str, dict[str, IPv4Interface]] = field(default_factory=dict)  # pair -> {node: 4094, node+"/l3": 4093}

    def as_dict(self) -> dict:
        return {
            "loopbacks": {k: str(v) for k, v in self.loopbacks.items()},
            **({"vteps": {k: str(v) for k, v in self.vteps.items()}} if self.vteps else {}),
            **({"mlag_vteps": {k: str(v) for k, v in self.mlag_vteps.items()}} if self.mlag_vteps else {}),
            "asns": dict(self.asns),
            "p2p": {k: {n: str(ip) for n, ip in v.items()} for k, v in self.p2p.items()},
            **({"mlag": {k: {n: str(ip) for n, ip in v.items()} for k, v in self.mlag.items()}} if self.mlag else {}),
        }


@dataclass
class Result:
    design: Design
    intent: FabricIntent
    allocations: Allocations
    switches: dict[str, SwitchModel]
    hosts: dict[str, HostModel]


# ---------------------------------------------------------------- helpers


def natural(name: str) -> tuple:
    """Sort key that orders leaf2 before leaf10."""
    return tuple(int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name))


def _link_id(link: Link) -> str:
    return f"{link.a}--{link.b}"


class _Ctx:
    def __init__(self, design: Design, intent: FabricIntent):
        self.design = design
        self.intent = intent
        self.role_order = list(intent.spec.pools.asn.keys())

    @property
    def evpn(self) -> bool:
        return self.intent.spec.overlay.type == "evpn-vxlan"

    @property
    def vtep_roles(self) -> list[str]:
        return self.intent.spec.overlay.vtep_roles or self.role_order[-1:]

    @property
    def rs_roles(self) -> list[str]:
        return self.intent.spec.overlay.route_server_roles or self.role_order[:1]

    def is_vtep(self, node: str) -> bool:
        return self.evpn and self.design.nodes[node].role in self.vtep_roles

    def is_switch(self, node: str) -> bool:
        return PLATFORMS[self.design.nodes[node].platform].is_switch

    def is_mlag(self, node: str) -> bool:
        return self.design.nodes[node].mlag

    def peer_link(self, link: Link) -> bool:
        """A link between two leaves both marked MLAG is a peer-link, not a fabric link."""
        return self.is_mlag(link.a.node) and self.is_mlag(link.b.node)

    def mlag_pairs(self) -> list[tuple[str, str]]:
        """Leaf pairs: two MLAG-marked VTEPs cabled to each other, in natural order."""
        marked = sorted((n for n in self.design.nodes if self.is_mlag(n)), key=natural)
        if not marked:
            return []
        for n in marked:
            if not self.is_switch(n):
                raise EngineError(f"{n}: only switches can be MLAG leaves")
            if not self.is_vtep(n):
                raise EngineError(
                    f"{n} is marked MLAG: MLAG pairs are VTEPs of an evpn-vxlan fabric "
                    f"(VTEP roles: {', '.join(self.vtep_roles) if self.evpn else 'none, overlay is not evpn-vxlan'})"
                )
        peers: dict[str, set[str]] = {n: set() for n in marked}
        for link in self.design.links:
            if self.peer_link(link):
                peers[link.a.node].add(link.b.node)
                peers[link.b.node].add(link.a.node)
        for n, ps in peers.items():
            if not ps:
                raise EngineError(
                    f"{n} is marked MLAG but has no MLAG peer: cable it to one other leaf marked MLAG"
                )
            if len(ps) > 1:
                raise EngineError(
                    f"{n} is cabled to {', '.join(sorted(ps, key=natural))}: an MLAG leaf has one peer"
                )
        return sorted({tuple(sorted((n, next(iter(ps))), key=natural)) for n, ps in peers.items()},
                      key=lambda p: natural(p[0]))

    def peer_of(self, node: str) -> str | None:
        for a, b in self.mlag_pairs():
            if node in (a, b):
                return b if node == a else a
        return None

    def tier(self, node: str) -> int:
        return self.role_order.index(self.design.nodes[node].role)

    def switches(self) -> list[str]:
        return sorted(
            (n for n in self.design.nodes if self.is_switch(n)),
            key=lambda n: (self.tier(n), natural(n)),
        )

    def fabric_links(self) -> list[tuple[Endpoint, Endpoint, Link]]:
        """Switch-to-switch links as (upper, lower, link), sorted for allocation."""
        out = []
        for link in self.design.links:
            if not (self.is_switch(link.a.node) and self.is_switch(link.b.node)):
                continue
            if self.peer_link(link):
                continue
            a, b = link.a, link.b
            if (self.tier(b.node), natural(b.node), natural(b.iface)) < (
                self.tier(a.node), natural(a.node), natural(a.iface)
            ):
                a, b = b, a
            out.append((a, b, link))
        out.sort(
            key=lambda t: (
                self.tier(t[0].node), natural(t[0].node), natural(t[1].node), natural(t[0].iface)
            )
        )
        return out


# ---------------------------------------------------------------- pipeline


def check_fit(design: Design, intent: FabricIntent) -> None:
    if intent.spec.design != design.metadata.name:
        raise EngineError(
            f"intent targets design {intent.spec.design!r}, got {design.metadata.name!r}"
        )
    roles = set(intent.spec.pools.asn)
    for name, nd in design.nodes.items():
        plat = PLATFORMS[nd.platform]
        if plat.is_switch and nd.role not in roles:
            raise EngineError(f"node {name}: role {nd.role!r} has no ASN in pools.asn")
        if plat.is_switch and plat.templates is None:
            raise EngineError(f"node {name}: no config templates for {plat.name} yet")
    for att in intent.spec.attachments:
        nd = design.nodes.get(att.host)
        if nd is None:
            raise EngineError(f"attachment: host {att.host!r} is not in the design")
        if PLATFORMS[nd.platform].is_switch:
            raise EngineError(f"attachment: {att.host!r} is a switch, not a host")


def allocate(design: Design, intent: FabricIntent) -> Allocations:
    ctx = _Ctx(design, intent)
    pools = intent.spec.pools
    alloc = Allocations()

    switches = ctx.switches()
    lo_hosts = list(pools.loopback.hosts())
    if len(switches) > len(lo_hosts):
        raise EngineError(f"loopback pool {pools.loopback} too small for {len(switches)} switches")
    for i, node in enumerate(switches):
        alloc.loopbacks[node] = IPv4Interface(f"{lo_hosts[i]}/32")
    if ctx.evpn:
        # VTEP address uses the same host offset as Loopback0 (10.0.0.3 -> 10.0.1.3)
        vt_hosts = list(pools.vtep.hosts())  # type: ignore[union-attr]
        for i, node in enumerate(switches):
            if not ctx.is_vtep(node):
                continue
            if i >= len(vt_hosts):
                raise EngineError(f"vtep pool {pools.vtep} too small")
            alloc.vteps[node] = IPv4Interface(f"{vt_hosts[i]}/32")
    pairs = ctx.mlag_pairs()
    if pairs and (intent.spec.multicast.l2 or intent.spec.multicast.irb):
        # EVPN multicast on MLAG: each leaf keeps its own Loopback1 (it roots its own PIM-SSM tree
        # and decides which underlay groups it joins); the pair shares Loopback2 for unicast.
        if pools.mlag_vtep is None:
            raise EngineError("multicast with MLAG leaf pairs needs pools.mlag_vtep "
                              "(the shared VTEP address of each pair, Loopback2)")
        hosts = list(pools.mlag_vtep.hosts())
        for a, b in pairs:
            i = switches.index(a)
            if i >= len(hosts):
                raise EngineError(f"mlag_vtep pool {pools.mlag_vtep} too small")
            alloc.mlag_vteps[a] = alloc.mlag_vteps[b] = IPv4Interface(f"{hosts[i]}/32")
    else:
        for a, b in pairs:  # an MLAG pair is one VTEP to the fabric: the first leaf's address
            alloc.vteps[b] = alloc.vteps[a]

    second = {b for _, b in pairs}
    for role, spec in pools.asn.items():
        members = sorted((n for n in switches if design.nodes[n].role == role), key=natural)
        if isinstance(spec, int):
            for n in members:
                alloc.asns[n] = spec
        else:
            lo, hi = map(int, spec.split("-"))
            units = [n for n in members if n not in second]  # a pair takes one ASN
            if len(units) > hi - lo + 1:
                raise EngineError(f"ASN range {spec} too small for {len(units)} {role} nodes or pairs")
            for i, n in enumerate(units):
                alloc.asns[n] = lo + i
            for a, b in pairs:
                if b in members:
                    alloc.asns[b] = alloc.asns[a]

    links = ctx.fabric_links()
    subnets = pools.p2p.subnets(new_prefix=31)
    for upper, lower, link in links:
        try:
            net = next(subnets)
        except StopIteration:
            raise EngineError(f"p2p pool {pools.p2p} too small for {len(links)} fabric links")
        a_ip, b_ip = net.network_address, net.network_address + 1
        alloc.p2p[_link_id(link)] = {
            str(upper): IPv4Interface(f"{a_ip}/31"),
            str(lower): IPv4Interface(f"{b_ip}/31"),
        }
    for a, b in pairs:  # two /31 per pair, after the fabric links: VLAN 4094, then VLAN 4093
        nets = []
        for _ in range(2):
            try:
                nets.append(next(subnets))
            except StopIteration:
                raise EngineError(f"p2p pool {pools.p2p} too small for the fabric links and MLAG peerings") from None
        alloc.mlag[f"{a}--{b}"] = {
            a: IPv4Interface(f"{nets[0].network_address}/31"), b: IPv4Interface(f"{nets[0].network_address + 1}/31"),
            f"{a}/l3": IPv4Interface(f"{nets[1].network_address}/31"), f"{b}/l3": IPv4Interface(f"{nets[1].network_address + 1}/31"),
        }
    return alloc


def resolve(design: Design, intent: FabricIntent) -> Result:
    if intent.spec.campus is not None:
        from .campus import resolve_campus  # collapsed-core campus: its own model, like a branch
        return resolve_campus(design, intent)
    if intent.spec.branch is not None:
        from .branch import resolve_branch  # branch sites have their own, much smaller, model
        return resolve_branch(design, intent)
    check_fit(design, intent)
    ctx = _Ctx(design, intent)
    alloc = allocate(design, intent)
    spec = intent.spec
    netidx = spec.network_index()

    ifaces: dict[str, list[Interface]] = {n: [] for n in ctx.switches()}
    neighbors: dict[str, list[BgpNeighbor]] = {n: [] for n in ctx.switches()}
    evpn_nbrs: dict[str, list[BgpNeighbor]] = {n: [] for n in ctx.switches()}
    advertise: dict[str, list[IPv4Network]] = {n: [] for n in ctx.switches()}

    for node in ctx.switches():
        lo = alloc.loopbacks[node]
        ifaces[node].append(Interface(name="Loopback0", clab_name="lo0", ip=lo, kind="loopback"))
        advertise[node].append(lo.network)
        if node in alloc.vteps:
            vt = alloc.vteps[node]
            ifaces[node].append(
                Interface(
                    name="Loopback1", clab_name="lo1", ip=vt, kind="loopback", description="VTEP"
                )
            )
            advertise[node].append(vt.network)
        if node in alloc.mlag_vteps:
            mv = alloc.mlag_vteps[node]
            ifaces[node].append(Interface(name="Loopback2", clab_name="lo2", ip=mv, kind="loopback",
                                          description="MLAG shared VTEP"))
            advertise[node].append(mv.network)
        if ctx.is_vtep(node):
            off = int(lo.ip) - int(spec.pools.loopback.network_address)
            for k, t in enumerate(t for t in spec.tenants if t.multicast):
                pool = t.multicast.loopback_pool
                a = pool.network_address + off
                if a not in pool or a in (pool.network_address, pool.broadcast_address):
                    raise EngineError(f"tenant {t.name}: multicast.loopback_pool {pool} too small for {node} (host offset {off})")
                ifaces[node].append(Interface(name=f"Loopback{100 + k}", clab_name=f"lo{100 + k}", vrf=t.name,
                                              ip=IPv4Interface(f"{a}/32"), kind="loopback",
                                              description=f"{t.name} multicast (PIM and IGMP source)"))
        l2m = spec.multicast.l2
        if l2m and l2m.querier_pool and ctx.is_vtep(node):
            off = int(lo.ip) - int(spec.pools.loopback.network_address)
            q = l2m.querier_pool.network_address + off
            if q not in l2m.querier_pool or q in (l2m.querier_pool.network_address, l2m.querier_pool.broadcast_address):
                raise EngineError(f"multicast.l2.querier_pool {l2m.querier_pool} too small for {node} (host offset {off})")
            ifaces[node].append(Interface(name="Loopback10", clab_name="lo10", ip=IPv4Interface(f"{q}/32"),
                                          kind="loopback", description="IGMP snooping querier"))

    # fabric links: addresses + eBGP underlay sessions both ways
    for upper, lower, link in ctx.fabric_links():
        ips = alloc.p2p[_link_id(link)]
        for me, peer in ((upper, lower), (lower, upper)):
            plat = PLATFORMS[design.nodes[me.node].platform]
            ifaces[me.node].append(
                Interface(
                    name=plat.native_iface(me.iface),
                    clab_name=me.iface,
                    ip=ips[str(me)],
                    mtu=spec.underlay.fabric_mtu,
                    kind="fabric",
                    peer=str(peer),
                )
            )
            neighbors[me.node].append(
                BgpNeighbor(
                    ip=str(ips[str(peer)].ip), asn=alloc.asns[peer.node], peer_node=peer.node
                )
            )

    # EVPN overlay: every VTEP peers with every route server, loopback to loopback
    if ctx.evpn:
        rs = [n for n in ctx.switches() if design.nodes[n].role in ctx.rs_roles]
        vteps = [n for n in ctx.switches() if ctx.is_vtep(n)]
        if vteps and not rs:
            raise EngineError(
                f"evpn-vxlan: VTEPs need a route server (roles: {', '.join(ctx.rs_roles)})"
            )
        for v in vteps:
            for r in rs:
                if v == r:
                    continue
                evpn_nbrs[v].append(
                    BgpNeighbor(ip=str(alloc.loopbacks[r].ip), asn=alloc.asns[r], peer_node=r)
                )
                evpn_nbrs[r].append(
                    BgpNeighbor(ip=str(alloc.loopbacks[v].ip), asn=alloc.asns[v], peer_node=v)
                )

    # MLAG leaf pairs: peer-link members, the MLAG session and the iBGP underlay session
    mlag: dict[str, MlagPeering] = {}
    for a, b in ctx.mlag_pairs():
        ips = alloc.mlag[f"{a}--{b}"]
        for me, peer in ((a, b), (b, a)):
            plat = PLATFORMS[design.nodes[me].platform]
            members = []
            for link in design.links:
                if ctx.peer_link(link) and {link.a.node, link.b.node} == {me, peer}:
                    mine, theirs = (link.a, link.b) if link.a.node == me else (link.b, link.a)
                    members.append((mine, theirs))
            members.sort(key=lambda t: plat.iface_sort_key(t[0].iface))
            for mine, theirs in members:
                ifaces[me].append(Interface(
                    name=plat.native_iface(mine.iface), clab_name=mine.iface, kind="lag-member",
                    description="MLAG peer-link", channel_group=1000, peer=str(theirs)))
            mlag[me] = MlagPeering(
                domain=f"{a}-{b}", peer=peer, peer_link=[plat.native_iface(m.iface) for m, _ in members],
                ip=ips[me], peer_ip=str(ips[peer].ip), l3_ip=ips[f"{me}/l3"], l3_peer_ip=str(ips[f"{peer}/l3"].ip))

    # host attachments
    hosts: dict[str, HostModel] = {}
    port_channels: dict[str, list[PortChannel]] = {n: [] for n in ctx.switches()}

    def uplinks_of(host: str):
        return sorted(
            (
                (l.a, l.b) if l.b.node == host else (l.b, l.a)
                for l in design.links
                if host in (l.a.node, l.b.node)
            ),
            key=lambda t: (natural(t[1].iface)),
        )

    multihomed = sorted(
        (a for a in spec.attachments if len(uplinks_of(a.host)) > 1), key=lambda a: natural(a.host)
    )
    lag_ids: dict[str, int] = {}
    taken = {a.lag_id for a in multihomed if a.lag_id}
    nxt = 10
    for a in multihomed:
        if a.lag_id:
            lag_ids[a.host] = a.lag_id
            continue
        while nxt in taken:
            nxt += 1
        lag_ids[a.host] = nxt
        taken.add(nxt)
        nxt += 1
    if len(set(lag_ids.values())) != len(lag_ids):
        raise EngineError("lag_id must be unique across multihomed hosts")

    for att in spec.attachments:
        net = netidx[att.network]
        uplinks = uplinks_of(att.host)
        if not uplinks:
            raise EngineError(f"host {att.host}: not cabled to anything")
        for sw_ep, _ in uplinks:
            if not ctx.is_switch(sw_ep.node):
                raise EngineError(f"host {att.host}: must connect to a switch, not {sw_ep.node}")
        multi = len(uplinks) > 1
        if multi and not ctx.evpn:
            raise EngineError(
                f"host {att.host} has {len(uplinks)} links: multihoming needs overlay evpn-vxlan"
            )
        if multi:
            leaves = [sw.node for sw, _ in uplinks]
            if len(set(leaves)) != len(leaves):
                raise EngineError(
                    f"host {att.host}: two links to the same switch; "
                    "multihoming uses one link per leaf"
                )
        if ctx.evpn:
            for sw_ep, _ in uplinks:
                if not ctx.is_vtep(sw_ep.node):
                    raise EngineError(
                        f"host {att.host}: {sw_ep.node} is not a VTEP "
                        f"(VTEP roles: {', '.join(ctx.vtep_roles)})"
                    )
            leaves = [sw.node for sw, _ in uplinks]
            if multi and any(ctx.is_mlag(n) for n in leaves):
                if len(leaves) != 2 or ctx.peer_of(leaves[0]) != leaves[1]:
                    raise EngineError(
                        f"host {att.host}: a host on an MLAG leaf is dual-homed to the two leaves "
                        f"of its pair, not across pairs or to other leaves (found {', '.join(leaves)})"
                    )
                lag = lag_ids[att.host]
                for sw_ep, host_ep in uplinks:
                    plat = PLATFORMS[design.nodes[sw_ep.node].platform]
                    member = plat.native_iface(sw_ep.iface)
                    ifaces[sw_ep.node].append(Interface(
                        name=member, clab_name=sw_ep.iface, kind="lag-member",
                        description=att.host, channel_group=lag, peer=str(host_ep)))
                    port_channels[sw_ep.node].append(
                        PortChannel(id=lag, vlan=net.vlan, description=att.host, mlag=lag, members=[member]))
            elif multi:
                lag = lag_ids[att.host]
                ident = es_identity(lag)
                for sw_ep, host_ep in uplinks:
                    plat = PLATFORMS[design.nodes[sw_ep.node].platform]
                    member = plat.native_iface(sw_ep.iface)
                    ifaces[sw_ep.node].append(
                        Interface(
                            name=member, clab_name=sw_ep.iface, kind="lag-member",
                            description=att.host, channel_group=lag, peer=str(host_ep),
                        )
                    )
                    port_channels[sw_ep.node].append(
                        PortChannel(
                            id=lag, vlan=net.vlan, description=att.host, members=[member], **ident
                        )
                    )
            else:
                sw_ep, host_ep = uplinks[0]
                plat = PLATFORMS[design.nodes[sw_ep.node].platform]
                ifaces[sw_ep.node].append(
                    Interface(
                        name=plat.native_iface(sw_ep.iface), clab_name=sw_ep.iface,
                        kind="access-l2", vlan=net.vlan, peer=str(host_ep),
                    )
                )
            same_vrf = [n for n in netidx.values() if n.tenant == net.tenant and n.key != net.key]
            routes = [n.prefix for n in same_vrf]
        else:
            sw_ep, host_ep = uplinks[0]
            plat = PLATFORMS[design.nodes[sw_ep.node].platform]
            gw = IPv4Interface(f"{net.gateway}/{net.prefix.prefixlen}")
            if any(
                i.kind == "access" and i.ip is not None and i.ip.network == net.prefix
                for i in ifaces[sw_ep.node]
            ):
                raise EngineError(
                    f"network {net.key} attached twice on {sw_ep.node}; "
                    "shared segments need the evpn-vxlan overlay"
                )
            ifaces[sw_ep.node].append(
                Interface(
                    name=plat.native_iface(sw_ep.iface),
                    clab_name=sw_ep.iface,
                    ip=gw,
                    kind="access",
                    peer=str(host_ep),
                )
            )
            advertise[sw_ep.node].append(net.prefix)
            routes = [n.prefix for n in spec.networks if n.name != net.key] + [spec.pools.loopback]
        hosts[att.host] = HostModel(
            name=att.host,
            iface="bond0" if multi else uplinks[0][1].iface,
            members=[h.iface for _, h in uplinks] if multi else [],
            ip=att.ip,
            gateway=str(net.gateway),
            routes=routes,
            multicast=ctx.evpn and bool(
                spec.multicast.l2
                or (spec.multicast.irb and any(t.multicast for t in spec.tenants if t.name == net.tenant))
            ),
        )

    # tenant constructs, identical on every VTEP
    vlans = sorted(
        (
            Vlan(
                vlan=n.vlan, name=n.name, l2vni=n.l2vni, vrf=t.name,
                gateway=IPv4Interface(f"{n.gateway}/{n.prefix.prefixlen}"),
            )
            for t in spec.tenants
            for n in t.networks
        ),
        key=lambda v: v.vlan,
    )
    vrfs = sorted((Vrf(name=t.name, l3vni=t.l3vni) for t in spec.tenants), key=lambda v: v.name)
    seen: dict[str, str] = {}
    irb = spec.multicast.irb
    if irb:
        by_name = {v.name: v for v in vrfs}
        for k, t in enumerate(t for t in spec.tenants if t.multicast):
            g = t.multicast.underlay_group or (irb.underlay_pool.network_address + k + 1)
            if t.multicast.underlay_group is None and g not in irb.underlay_pool:
                raise EngineError(f"multicast.irb.underlay_pool {irb.underlay_pool} too small for VRF {t.name}")
            if not IPv4Network("232.0.0.0/8").supernet_of(IPv4Network(f"{g}/32")):
                raise EngineError(f"VRF {t.name}: underlay_group {g} is outside the SSM range 232.0.0.0/8")
            if str(g) in seen:
                raise EngineError(f"{seen[str(g)]} and VRF {t.name} share underlay group {g}")
            seen[str(g)] = f"VRF {t.name}"
            by_name[t.name].mcast_group = str(g)
            by_name[t.name].mcast_loopback = f"Loopback{100 + k}"
    l2m = spec.multicast.l2
    if l2m:
        by_vlan = {n.vlan: n for t in spec.tenants for n in t.networks}
        for v in vlans:
            g = by_vlan[v.vlan].underlay_group or (l2m.underlay_pool.network_address + v.vlan)
            if by_vlan[v.vlan].underlay_group is None and g not in l2m.underlay_pool:
                raise EngineError(f"multicast.l2.underlay_pool {l2m.underlay_pool} has no host offset "
                                  f"{v.vlan} for VLAN {v.vlan}: use a larger pool or set underlay_group")
            if not IPv4Network("232.0.0.0/8").supernet_of(IPv4Network(f"{g}/32")):
                raise EngineError(f"VLAN {v.vlan}: underlay_group {g} is outside the SSM range 232.0.0.0/8")
            if str(g) in seen:
                raise EngineError(f"{seen[str(g)]} and VLAN {v.vlan} share underlay group {g}")
            seen[str(g)] = f"VLAN {v.vlan}"
            v.mcast_group = str(g)

    def ip_key(n: BgpNeighbor):
        return tuple(map(int, n.ip.split(".")))

    switches: dict[str, SwitchModel] = {}
    for node in ctx.switches():
        plat = PLATFORMS[design.nodes[node].platform]
        loops = [i for i in ifaces[node] if i.kind == "loopback"]
        rest = sorted(
            (i for i in ifaces[node] if i.kind != "loopback"),
            key=lambda i: plat.iface_sort_key(i.clab_name),
        )
        is_vtep = ctx.is_vtep(node)
        switches[node] = SwitchModel(
            name=node,
            platform=plat.name,
            role=design.nodes[node].role,
            asn=alloc.asns[node],
            router_id=str(alloc.loopbacks[node].ip),
            loopback=alloc.loopbacks[node],
            interfaces=[*loops, *rest],
            bgp_neighbors=sorted(neighbors[node], key=ip_key),
            advertise=advertise[node],
            maximum_paths=spec.underlay.maximum_paths,
            overlay=spec.overlay.type,
            evpn_neighbors=sorted(evpn_nbrs[node], key=ip_key),
            route_server=ctx.evpn and design.nodes[node].role in ctx.rs_roles,
            vtep=alloc.vteps.get(node),
            mlag_vtep=alloc.mlag_vteps.get(node),
            vlans=vlans if is_vtep else [],
            vrfs=vrfs if is_vtep else [],
            anycast_mac=spec.overlay.anycast_mac if is_vtep else None,
            port_channels=sorted(port_channels[node], key=lambda p: p.id),
            mlag=mlag.get(node),
            multicast=bool(l2m or irb),
            igmp_querier=(
                next((str(i.ip.ip) for i in ifaces[node] if i.name == "Loopback10"), str(alloc.loopbacks[node].ip))
                if l2m and is_vtep else None
            ),
            internet=design.nodes[node].internet,
            mgmt_gateway=str(design.mgmt_gateway),
        )
    return Result(design, intent, alloc, switches, hosts)
