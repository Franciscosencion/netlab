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
    platform: Literal["ceos", "xrd", "linux"]
    role: str
    image: str | None = None
    internet: bool = False  # reach public addresses through the management network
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

    @model_validator(mode="after")
    def _gw(self):
        if self.gateway not in self.prefix:
            raise ValueError(f"network {self.name}: gateway {self.gateway} not in {self.prefix}")
        return self


class Tenant(Strict):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
    l3vni: int = Field(ge=1, le=16777215)
    networks: list[TenantNetwork]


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


class IntentSpec(Strict):
    design: str
    pools: Pools | None = None  # fabric intents; not used by a branch
    branch: BranchIntent | None = None
    underlay: Underlay = Underlay()
    overlay: Overlay = Overlay()
    networks: list[Network] = []  # overlay none: routed host ports
    tenants: list[Tenant] = []  # overlay evpn-vxlan: VRFs with VLAN/VNI networks
    attachments: list[Attachment] = []  # network = "<name>" or "<tenant>/<name>"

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
        if spec.branch is not None:
            if spec.overlay.type != "none" or spec.tenants or spec.networks:
                raise ValueError("a branch intent has no overlay, tenants or networks: VLANs live in branch.vlans")
            names = {v.name for v in spec.branch.vlans}
            for att in spec.attachments:
                if att.network not in names:
                    raise ValueError(f"attachment {att.host}: unknown branch VLAN {att.network!r}")
            return self
        if spec.pools is None:
            raise ValueError("pools is required (or a branch section for a branch site)")
        names = [n.name for n in spec.networks]
        if len(names) != len(set(names)):
            raise ValueError("network names must be unique")
        if spec.overlay.type == "none" and spec.tenants:
            raise ValueError("tenants need overlay type evpn-vxlan")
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
