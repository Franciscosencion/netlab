"""Design and intent documents (the two user-facing sources of truth)."""
from __future__ import annotations

import re
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .platforms import PLATFORMS


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Metadata(Strict):
    name: str = Field(pattern=r"^[a-z0-9]([a-z0-9-]{0,57}[a-z0-9])?$")


# ---------------------------------------------------------------- design


class PlatformDefaults(Strict):
    image: str | None = None


class NodeDef(Strict):
    platform: Literal["ceos", "sonic", "xrd", "linux"]
    role: str
    image: str | None = None
    internet: bool = False  # reach public addresses through the management network
    mlag: bool = False  # data center leaf: part of an MLAG pair with the leaf it is cabled to
    ui: dict | None = None  # canvas position etc.; ignored by the engine


class Endpoint(Strict):
    node: str
    iface: str

    def __str__(self) -> str:
        return f"{self.node}:{self.iface}"


class Link(Strict):
    a: Endpoint
    b: Endpoint


def _parse_endpoint(raw: str) -> Endpoint:
    if not isinstance(raw, str) or raw.count(":") != 1:
        raise ValueError(f"link endpoint must look like 'node:iface', got {raw!r}")
    node, iface = raw.split(":")
    return Endpoint(node=node, iface=iface)


class Design(Strict):
    apiVersion: Literal["netlab.io/v1"] = "netlab.io/v1"
    kind: Literal["Design"] = "Design"
    metadata: Metadata
    defaults: dict[str, PlatformDefaults] = {}
    mgmt_gateway: IPv4Address = IPv4Address("172.20.20.1")  # containerlab management network
    # "series": switches and routers follow the Network Infrastructure Design naming standard
    naming: Literal["free", "series"] = "free"
    nodes: dict[str, NodeDef]
    links: list[Link]

    @field_validator("links", mode="before")
    @classmethod
    def _links(cls, v):
        out = []
        for item in v:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                out.append({"a": _parse_endpoint(item[0]), "b": _parse_endpoint(item[1])})
            elif isinstance(item, dict) and "endpoints" in item:
                a, b = item["endpoints"]
                out.append({"a": _parse_endpoint(a), "b": _parse_endpoint(b)})
            else:
                out.append(item)
        return out

    @model_validator(mode="after")
    def _naming(self):
        if self.naming == "series":
            from .roles import naming_problems
            problems = naming_problems({n: (nd.platform, nd.role) for n, nd in self.nodes.items()})
            if problems:
                raise ValueError("naming standard: " + "; ".join(problems))
        return self

    @model_validator(mode="after")
    def _check(self):
        used: set[tuple[str, str]] = set()
        for link in self.links:
            for ep in (link.a, link.b):
                if ep.node not in self.nodes:
                    raise ValueError(f"link {link.a} -- {link.b}: unknown node {ep.node!r}")
                platform = PLATFORMS[self.nodes[ep.node].platform]
                if not re.fullmatch(platform.iface_pattern, ep.iface):
                    raise ValueError(
                        f"{ep}: interface name not valid for {platform.name} "
                        f"(expected pattern {platform.iface_pattern})"
                    )
                key = (ep.node, ep.iface)
                if key in used:
                    raise ValueError(f"{ep}: port used by more than one link")
                used.add(key)
            if link.a.node == link.b.node:
                raise ValueError(f"link {link.a} -- {link.b}: both ends on the same node")
        return self

    def image_for(self, node: str, overrides: dict[str, str] | None = None) -> str:
        nd = self.nodes[node]
        overrides = overrides or {}
        if nd.platform in overrides:
            return overrides[nd.platform]
        if nd.image:
            return nd.image
        if nd.platform in self.defaults and self.defaults[nd.platform].image:
            return self.defaults[nd.platform].image  # type: ignore[return-value]
        return PLATFORMS[nd.platform].default_image


# ---------------------------------------------------------------- intent


class Pools(Strict):
    loopback: IPv4Network
    p2p: IPv4Network
    vtep: IPv4Network | None = None  # VTEP loopbacks (Loopback1), needed for evpn-vxlan
    # Shared VTEP of an MLAG pair (Loopback2, vxlan mlag source-interface) when the fabric runs
    # EVPN multicast: each leaf then keeps its own Loopback1 to root its PIM-SSM trees.
    mlag_vtep: IPv4Network | None = None
    # role -> single ASN shared by the role, or "first-last" range (one ASN per node)
    asn: dict[str, int | str]

    @field_validator("asn")
    @classmethod
    def _asn(cls, v):
        for role, val in v.items():
            if isinstance(val, int):
                continue
            if not re.fullmatch(r"\d+-\d+", str(val)):
                raise ValueError(f"asn for role {role!r} must be an integer or 'first-last'")
            lo, hi = map(int, str(val).split("-"))
            if lo > hi:
                raise ValueError(f"asn range for role {role!r} is reversed")
        return v


class Underlay(Strict):
    protocol: Literal["ebgp"] = "ebgp"
    maximum_paths: int = Field(4, ge=1, le=128)
    fabric_mtu: int = Field(9000, ge=1280, le=9214)


class Overlay(Strict):
    type: Literal["none", "evpn-vxlan"] = "none"  # mpls-l3vpn arrives in Phase 3
    # evpn-vxlan: roles that act as VTEPs and as EVPN route servers.
    # Defaults: VTEPs = last role in pools.asn, route servers = first role.
    vtep_roles: list[str] = []
    route_server_roles: list[str] = []
    anycast_mac: str = Field("00:1c:73:00:00:99", pattern=r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")


class Network(Strict):
    name: str
    prefix: IPv4Network
    gateway: IPv4Address

    @model_validator(mode="after")
    def _gw(self):
        if self.gateway not in self.prefix:
            raise ValueError(f"network {self.name}: gateway {self.gateway} not in {self.prefix}")
        return self


class TenantNetwork(Strict):
    name: str
    vlan: int = Field(ge=2, le=4094)
    l2vni: int = Field(ge=1, le=16777215)
    prefix: IPv4Network
    gateway: IPv4Address
    # Layer 2 EVPN multicast: the underlay SSM group for this VLAN (default: multicast.underlay_pool
    # host offset = VLAN id, so VLAN 10 -> 232.1.1.10)
    underlay_group: IPv4Address | None = None

    @model_validator(mode="after")
    def _gw(self):
        if self.gateway not in self.prefix:
            raise ValueError(f"network {self.name}: gateway {self.gateway} not in {self.prefix}")
        return self


class TenantMulticast(Strict):
    """Multicast in this VRF. The loopback is the VRF's own multicast address on each VTEP: the
    IGMP snooping querier address (multicast.l2) and the PIM and IGMP source of the SVIs, which
    only have the anycast virtual address (multicast.irb, pim ipv4 local-interface)."""
    loopback_pool: IPv4Network  # one address per VTEP, same host offset as Loopback0
    loopback_id: int = Field(10, ge=3, le=8999)  # Loopback10 by default; unique per VRF (0-2 are the fabric's)
    underlay_group: IPv4Address | None = None  # OISM: VRF group, default multicast.irb.underlay_pool


class Tenant(Strict):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
    l3vni: int = Field(ge=1, le=16777215)
    networks: list[TenantNetwork]
    multicast: TenantMulticast | None = None


class L2Multicast(Strict):
    """Layer 2 EVPN multicast (RFC 9251, RFC 9572): IGMP snooping on the VTEPs, SMET and
    Join/Leave-Sync routes (redistribute igmp), and a wildcard S-PMSI per VLAN over a PIM-SSM tree
    in the underlay (PIM sparse mode on every fabric link)."""
    underlay_pool: IPv4Network = IPv4Network("232.1.1.0/24")  # VLAN n -> host offset n
    @model_validator(mode="after")
    def _ssm(self):
        if not self.underlay_pool.subnet_of(IPv4Network("232.0.0.0/8")):
            raise ValueError("multicast.underlay_pool must be inside the SSM range 232.0.0.0/8")
        return self


class IrbMulticast(Strict):
    """Layer 3 EVPN multicast (OISM, RFC 9625) for the tenants that set `multicast`: evpn multicast
    under the VRF (an SBD per VRF, SMET routes in the SBD), one underlay SSM group per VRF,
    multicast routing in the VRF, ip igmp and pim local-interface on its SVIs."""
    underlay_pool: IPv4Network = IPv4Network("232.1.0.0/24")  # n-th multicast VRF -> host offset n

    @model_validator(mode="after")
    def _ssm(self):
        if not self.underlay_pool.subnet_of(IPv4Network("232.0.0.0/8")):
            raise ValueError("multicast.irb.underlay_pool must be inside the SSM range 232.0.0.0/8")
        return self


class Multicast(Strict):
    l2: L2Multicast | None = None  # Layer 2 EVPN multicast (per-VLAN groups, redistribute igmp)
    irb: IrbMulticast | None = None  # Layer 3 EVPN multicast, OISM; PEG comes later


class Attachment(Strict):
    host: str
    network: str
    ip: IPv4Interface
    # Multihomed hosts (2+ links) get Port-Channel <lag_id> on every leaf they connect to.
    # Default: 10, 11, 12... in host name order. ESI and LACP system-id derive from it.
    lag_id: int | None = Field(None, ge=1, le=2000)


# ---------------------------------------------------------------- branch intent
# The medium branch of the Network Infrastructure Design series: WAN routers as gateways
# (VRRP per VLAN, VLANs in VRFs) and access switches, joined by a Layer 2 square of trunks.
# Field names follow the series' Ansible data, so a site file reads across directly.


class BranchVlan(Strict):
    id: int = Field(ge=2, le=4094)
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
    vrf: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
    subnet: IPv4Network


class AccessPorts(Strict):
    """User ports: every access switch port cabled to a host in the design."""
    vlan: int = Field(ge=2, le=4094)  # data, untagged (native VLAN)
    voice_vlan: int | None = Field(None, ge=2, le=4094)  # voice, tagged (phone VLAN)


class BranchIntent(Strict):
    site_name: str
    domain_name: str = "net.example.com"
    mgmt_vrf: str = "mgmt"
    ntp_servers: list[IPv4Address] = []
    syslog_servers: list[IPv4Address] = []
    dns_servers: list[IPv4Address] = []
    vlans: list[BranchVlan]
    access_ports: AccessPorts
    # Inside each subnet: gateway_host is the VRRP address; routers follow it, side A first.
    gateway_host: int = Field(1, ge=1)
    router_host_offset: int = Field(1, ge=1)
    vrrp_group: int = Field(1, ge=1, le=255)
    vrrp_priority_side_a: int = Field(110, ge=1, le=254)
    vrrp_priority_side_b: int = Field(100, ge=1, le=254)
    stp_priority_side_a: int = 4096
    stp_priority_side_b: int = 8192
    wan_router_role: str = "wan-router"
    access_role: str = "access"

    @model_validator(mode="after")
    def _check(self):
        for what, vals in (("VLAN id", [v.id for v in self.vlans]), ("VLAN name", [v.name for v in self.vlans])):
            dup = sorted({str(x) for x in vals if vals.count(x) > 1})
            if dup:
                raise ValueError(f"duplicate {what}: {', '.join(dup)}")
        ids = {v.id for v in self.vlans}
        for name, vid in (("access_ports.vlan", self.access_ports.vlan), ("access_ports.voice_vlan", self.access_ports.voice_vlan)):
            if vid is not None and vid not in ids:
                raise ValueError(f"{name} {vid} is not one of the branch VLANs")
        for p in (self.stp_priority_side_a, self.stp_priority_side_b):
            if p % 4096 or not 0 <= p <= 61440:
                raise ValueError(f"spanning tree priority {p} must be a multiple of 4096 up to 61440")
        if self.vrrp_priority_side_a <= self.vrrp_priority_side_b:
            raise ValueError("vrrp_priority_side_a must be higher than side B, so side A is the active gateway")
        return self


# ---------------------------------------------------------------- campus intent
# Single-building campus with a collapsed core: an MLAG core pair is the gateway of every VLAN
# (anycast, VARP), access switches uplink with one port-channel to both. OSPF area 0 joins the
# core, the WAN routers and, with local internet, the external firewall. The WAN routers peer
# eBGP with the MPLS provider and summarise in both directions; internet is local (er + ef,
# default by iBGP to ef, type 5 into OSPF) or backhauled over the WAN.


class CampusVlan(Strict):
    id: int = Field(ge=2, le=4000)  # 4093/4094 are the core pair's MLAG VLANs
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
    subnet: IPv4Network


class CampusWan(Strict):
    # lab provider routers (role provider) and their ASNs: one provider per WAN router, never two
    # WAN routers on the same provider, so losing a provider never cuts the site off
    providers: dict[str, int]
    # what the WAN routers put into OSPF for everything learned from the WAN
    summary: IPv4Network = IPv4Network("10.64.0.0/10")
    # lab only: prefixes the provider router announces, standing in for the DC and other sites
    lab_prefixes: list[IPv4Network] = [IPv4Network("10.96.0.0/16"), IPv4Network("10.64.16.0/20")]


class CampusIntent(Strict):
    site_name: str
    domain_name: str = "net.example.com"
    mgmt_vrf: str = "mgmt"
    ntp_servers: list[IPv4Address] = []
    syslog_servers: list[IPv4Address] = []
    dns_servers: list[IPv4Address] = []
    site_block: IPv4Network  # the campus summary advertised to the WAN
    loopbacks: IPv4Network  # one /32 per router, firewall and core switch
    p2p: IPv4Network  # /31 per routed link
    vlans: list[CampusVlan]
    access_ports: AccessPorts
    asn: int = Field(ge=1, le=4294967295)  # the campus WAN routers
    wan: CampusWan
    internet: Literal["local", "backhaul"] = "local"
    internet_asn: int = Field(65201, ge=1, le=4294967295)  # external firewall and routers (iBGP)
    # lab ISP routers (role isp) and their ASNs: one ISP per external router, never the same ISP twice
    isps: dict[str, int] = {}
    # internet edge: the external switches carry one VLAN between the firewalls and the external
    # routers, whose ports on it are routed ports in edge_subnet (firewalls first, then routers)
    edge_vlan: int = Field(100, ge=2, le=4000)
    edge_subnet: IPv4Network | None = None
    # lab only: an address every ISP (or, backhauled, every provider) holds, standing in for the internet
    internet_test_address: IPv4Address = IPv4Address("198.51.100.1")
    virtual_mac: str = Field("00:1c:73:00:00:99", pattern=r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")
    core_role: str = "core"
    access_role: str = "access"
    wan_router_role: str = "wan-router"
    firewall_role: str = "external-firewall"
    internet_router_role: str = "external-router"
    external_switch_role: str = "external-switch"
    provider_role: str = "provider"
    isp_role: str = "isp"

    @model_validator(mode="after")
    def _check(self):
        for what, vals in (("VLAN id", [v.id for v in self.vlans]), ("VLAN name", [v.name for v in self.vlans])):
            dup = sorted({str(x) for x in vals if vals.count(x) > 1})
            if dup:
                raise ValueError(f"duplicate {what}: {', '.join(dup)}")
        ids = {v.id for v in self.vlans}
        for name, vid in (("access_ports.vlan", self.access_ports.vlan), ("access_ports.voice_vlan", self.access_ports.voice_vlan)):
            if vid is not None and vid not in ids:
                raise ValueError(f"{name} {vid} is not one of the campus VLANs")
        if self.internet == "local" and not self.isps:
            raise ValueError("local internet needs isps: the ISP routers and their ASNs")
        if self.internet == "local" and self.edge_subnet is None:
            raise ValueError("local internet needs edge_subnet: the routed ports of the firewalls and external routers")
        inside = [("loopbacks", self.loopbacks), ("p2p", self.p2p)] + [(f"VLAN {v.name}", v.subnet) for v in self.vlans]
        if self.edge_subnet is not None:
            inside.append(("edge_subnet", self.edge_subnet))
        if self.edge_vlan in ids:
            raise ValueError(f"edge_vlan {self.edge_vlan} is also a campus VLAN")
        for name, net in inside:
            if not net.subnet_of(self.site_block):
                raise ValueError(f"{name} {net} is outside site_block {self.site_block}")
        for i, (a, na) in enumerate(inside):
            for b, nb in inside[i + 1:]:
                if na.overlaps(nb):
                    raise ValueError(f"{a} {na} overlaps {b} {nb}")
        if not self.site_block.subnet_of(self.wan.summary):
            raise ValueError(f"site_block {self.site_block} should sit inside the WAN summary {self.wan.summary}")
        asns = [self.asn, self.internet_asn, *self.wan.providers.values(), *self.isps.values()]
        if len(asns) != len(set(asns)):
            raise ValueError("asn, internet_asn and every provider and ISP ASN must all differ")
        return self


class IntentSpec(Strict):
    design: str
    pools: Pools | None = None  # fabric intents; not used by a branch or campus
    branch: BranchIntent | None = None
    campus: CampusIntent | None = None
    underlay: Underlay = Underlay()
    overlay: Overlay = Overlay()
    networks: list[Network] = []  # overlay none: routed host ports
    tenants: list[Tenant] = []  # overlay evpn-vxlan: VRFs with VLAN/VNI networks
    attachments: list[Attachment] = []  # network = "<name>" or "<tenant>/<name>"
    multicast: Multicast = Multicast()

    def network_index(self) -> dict[str, "NetRef"]:
        out: dict[str, NetRef] = {}
        for n in self.networks:
            out[n.name] = NetRef(key=n.name, prefix=n.prefix, gateway=n.gateway)
        for t in self.tenants:
            for n in t.networks:
                key = f"{t.name}/{n.name}"
                out[key] = NetRef(
                    key=key, prefix=n.prefix, gateway=n.gateway,
                    tenant=t.name, vlan=n.vlan, name=n.name,
                )
        return out


class NetRef(Strict):
    key: str
    prefix: IPv4Network
    gateway: IPv4Address
    tenant: str | None = None
    vlan: int | None = None
    name: str | None = None


class FabricIntent(Strict):
    apiVersion: Literal["netlab.io/v1"] = "netlab.io/v1"
    kind: Literal["FabricIntent"] = "FabricIntent"
    metadata: Metadata
    spec: IntentSpec

    @model_validator(mode="after")
    def _check(self):
        spec = self.spec
        if spec.branch is not None and spec.campus is not None:
            raise ValueError("an intent is a branch or a campus, not both")
        if spec.campus is not None:
            if spec.overlay.type != "none" or spec.tenants or spec.networks:
                raise ValueError("a campus intent has no overlay, tenants or networks: VLANs live in campus.vlans")
            names = {v.name for v in spec.campus.vlans}
            for att in spec.attachments:
                if att.network not in names:
                    raise ValueError(f"attachment {att.host}: unknown campus VLAN {att.network!r}")
            return self
        if spec.branch is not None:
            if spec.overlay.type != "none" or spec.tenants or spec.networks:
                raise ValueError("a branch intent has no overlay, tenants or networks: VLANs live in branch.vlans")
            names = {v.name for v in spec.branch.vlans}
            for att in spec.attachments:
                if att.network not in names:
                    raise ValueError(f"attachment {att.host}: unknown branch VLAN {att.network!r}")
            return self
        if spec.pools is None:
            raise ValueError("pools is required (or a branch or campus section)")
        names = [n.name for n in spec.networks]
        if len(names) != len(set(names)):
            raise ValueError("network names must be unique")
        if spec.overlay.type == "none" and spec.tenants:
            raise ValueError("tenants need overlay type evpn-vxlan")
        if spec.multicast.l2 and spec.overlay.type != "evpn-vxlan":
            raise ValueError("multicast.l2 needs overlay type evpn-vxlan")
        if spec.multicast.irb and spec.overlay.type != "evpn-vxlan":
            raise ValueError("multicast.irb needs overlay type evpn-vxlan")
        mt = [t.name for t in spec.tenants if t.multicast]
        if mt and not (spec.multicast.irb or spec.multicast.l2):
            raise ValueError(f"tenant {mt[0]} sets multicast: add multicast.l2 or multicast.irb to the intent")
        if not spec.multicast.irb and any(t.multicast and t.multicast.underlay_group for t in spec.tenants):
            raise ValueError("a tenant multicast.underlay_group needs multicast.irb (OISM)")
        if spec.multicast.l2:
            for t in spec.tenants:
                if not t.multicast:
                    raise ValueError(f"tenant {t.name}: multicast.l2 needs multicast.loopback_pool on the tenant "
                                     "(the IGMP snooping querier address, in the VRF of its SVIs)")
        ids = [t.multicast.loopback_id for t in spec.tenants if t.multicast]
        if len(ids) != len(set(ids)):
            raise ValueError("tenant multicast.loopback_id must be unique per VRF")
        if spec.multicast.irb and not mt:
            raise ValueError("multicast.irb: no tenant sets multicast (loopback_pool)")
        if spec.overlay.type == "evpn-vxlan":
            if spec.networks:
                raise ValueError("with evpn-vxlan, put networks inside tenants")
            if spec.pools.vtep is None:
                raise ValueError("evpn-vxlan needs pools.vtep")
            roles = list(spec.pools.asn)
            for r in spec.overlay.vtep_roles + spec.overlay.route_server_roles:
                if r not in roles:
                    raise ValueError(f"overlay role {r!r} has no ASN in pools.asn")
            vlans, vnis, tnames = [], [], []
            for t in spec.tenants:
                tnames.append(t.name)
                vnis.append(t.l3vni)
                if len({n.name for n in t.networks}) != len(t.networks):
                    raise ValueError(f"tenant {t.name}: network names must be unique")
                for n in t.networks:
                    vlans.append(n.vlan)
                    vnis.append(n.l2vni)
            for what, vals in (("tenant name", tnames), ("VLAN", vlans), ("VNI", vnis)):
                dup = sorted({v for v in vals if vals.count(v) > 1})
                if dup:
                    raise ValueError(f"duplicate {what}: {', '.join(map(str, dup))}")
        index = spec.network_index()
        for att in spec.attachments:
            net = index.get(att.network)
            if net is None:
                raise ValueError(f"attachment {att.host}: unknown network {att.network!r}")
            if att.ip.network != net.prefix:
                raise ValueError(f"attachment {att.host}: {att.ip} is not in {net.prefix}")
            if att.ip.ip == net.gateway:
                raise ValueError(f"attachment {att.host}: {att.ip.ip} is the gateway address")
        return self
