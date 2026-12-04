"""Branch intent: design + branch section -> per-device models for the medium branch.

Mirrors the Network Infrastructure Design series' Ansible example, so netlab and the series'
playbooks build the same configuration from the same values:
  - side A is the odd-numbered device, side B the even one (wr01 A, wr02 B)
  - each WAN router is the gateway of every VLAN: VRRP on the SVI, side A higher priority,
    router address = gateway_host + router_host_offset + device number - 1
  - side A router is the spanning tree root, side B the backup root
  - links between WAN routers and access switches are trunks carrying every VLAN
  - access switch ports cabled to hosts are user ports: data untagged, voice tagged
"""
from __future__ import annotations

import re
from ipaddress import IPv4Interface, IPv4Network

from pydantic import BaseModel

from .engine import Allocations, EngineError, HostModel, Interface, Result, natural
from .models import BranchIntent, Design, FabricIntent
from .platforms import PLATFORMS


class BranchVlanModel(BaseModel):
    id: int
    name: str
    vrf: str
    ip: IPv4Interface | None = None  # router SVI address
    vip: str | None = None  # VRRP address


class BranchSwitch(BaseModel):
    """One WAN router or access switch. Shaped so render and lint treat it like a fabric switch."""
    template: str = "branch"
    name: str
    platform: str
    role: str
    kind: str  # wan-router | access
    side: str  # A | B
    number: int
    site_name: str
    domain_name: str
    mgmt_vrf: str
    ntp_servers: list[str]
    syslog_servers: list[str]
    dns_servers: list[str]
    vlans: list[BranchVlanModel]
    vrfs: list[str]  # VRFs of the VLANs, in first-seen order
    vlan_list: str  # every VLAN id, for trunks: 10,20,30,99
    stp_priority: int | None = None  # WAN routers only
    vrrp_group: int
    vrrp_priority: int | None = None
    trunks: list[Interface]  # to the other layer, every VLAN
    user_ports: list[Interface]  # to hosts (access switches)
    data_vlan: int | None = None
    voice_vlan: int | None = None
    interfaces: list[Interface]  # everything with an address, for lint
    internet: bool = False
    mgmt_gateway: str = "172.20.20.1"
    # what lint expects of every switch
    asn: int = 0
    bgp_neighbors: list = []
    evpn_neighbors: list = []


def _number(name: str) -> int:
    m = re.search(r"(\d+)$", name)
    if not m:
        raise EngineError(f"{name}: a branch device name must end in its number (wr01, as02), to tell side A from B")
    return int(m.group(1))


def _nth(subnet: IPv4Network, n: int) -> IPv4Interface:
    if not 1 <= n <= subnet.num_addresses - 2:
        raise EngineError(f"host {n} is not a usable address in {subnet}")
    return IPv4Interface(f"{subnet.network_address + n}/{subnet.prefixlen}")


def resolve_branch(design: Design, intent: FabricIntent) -> Result:
    br: BranchIntent = intent.spec.branch  # type: ignore[assignment]
    kinds = {br.wan_router_role: "wan-router", br.access_role: "access"}
    devices = sorted((n for n, nd in design.nodes.items() if nd.role in kinds), key=natural)
    if not any(design.nodes[n].role == br.wan_router_role for n in devices):
        raise EngineError(f"a branch needs at least one device with role {br.wan_router_role!r}")
    for n in devices:
        if design.nodes[n].platform != "ceos":
            raise EngineError(f"{n}: branch configs are generated for cEOS only")
    hosts = {n for n, nd in design.nodes.items() if nd.platform == "linux"}

    vrfs = list(dict.fromkeys(v.vrf for v in br.vlans))
    vlan_ids = ",".join(str(v.id) for v in br.vlans)
    switches: dict[str, BranchSwitch] = {}
    for name in devices:
        nd = design.nodes[name]
        kind = kinds[nd.role]
        num = _number(name)
        side = "A" if num % 2 == 1 else "B"
        plat = PLATFORMS[nd.platform]
        trunks, user_ports = [], []
        for link in design.links:
            for me, peer in ((link.a, link.b), (link.b, link.a)):
                if me.node != name:
                    continue
                peer_kind = kinds.get(design.nodes[peer.node].role)
                iface = Interface(
                    name=plat.native_iface(me.iface), clab_name=me.iface, kind="trunk",
                    description=f"to {peer.node} {peer.iface}", peer=str(peer),
                )
                if peer_kind and peer_kind != kind:
                    trunks.append(iface)
                elif kind == "access" and peer.node in hosts:
                    iface.kind, iface.description = "user", "user access"
                    user_ports.append(iface)
        trunks.sort(key=lambda i: plat.iface_sort_key(i.clab_name))
        user_ports.sort(key=lambda i: plat.iface_sort_key(i.clab_name))

        vlans, addressed = [], []
        for v in br.vlans:
            m = BranchVlanModel(id=v.id, name=v.name, vrf=v.vrf)
            if kind == "wan-router":
                m.ip = _nth(v.subnet, br.gateway_host + br.router_host_offset + num - 1)
                m.vip = str(_nth(v.subnet, br.gateway_host).ip)
                addressed.append(Interface(name=f"Vlan{v.id}", clab_name=f"vlan{v.id}", ip=m.ip, kind="svi"))
            vlans.append(m)
        router = kind == "wan-router"
        switches[name] = BranchSwitch(
            name=name, platform=nd.platform, role=nd.role, kind=kind, side=side, number=num,
            site_name=br.site_name, domain_name=br.domain_name, mgmt_vrf=br.mgmt_vrf,
            ntp_servers=[str(x) for x in br.ntp_servers], syslog_servers=[str(x) for x in br.syslog_servers],
            dns_servers=[str(x) for x in br.dns_servers],
            vlans=vlans, vrfs=vrfs if router else [], vlan_list=vlan_ids,
            stp_priority=(br.stp_priority_side_a if side == "A" else br.stp_priority_side_b) if router else None,
            vrrp_group=br.vrrp_group,
            vrrp_priority=(br.vrrp_priority_side_a if side == "A" else br.vrrp_priority_side_b) if router else None,
            trunks=trunks, user_ports=user_ports,
            data_vlan=br.access_ports.vlan, voice_vlan=br.access_ports.voice_vlan,
            interfaces=addressed, internet=nd.internet, mgmt_gateway=str(design.mgmt_gateway),
        )

    # hosts: an address in their VLAN, the VRRP address as gateway for the rest of the site
    by_name = {v.name: v for v in br.vlans}
    host_models: dict[str, HostModel] = {}
    for att in intent.spec.attachments:
        if att.host not in hosts:
            raise EngineError(f"attachment {att.host}: not a Linux host in the design")
        v = by_name[att.network]
        if att.ip.network != v.subnet:
            raise EngineError(f"attachment {att.host}: {att.ip} is not in {v.subnet}")
        vip = _nth(v.subnet, br.gateway_host).ip
        if att.ip.ip == vip:
            raise EngineError(f"attachment {att.host}: {att.ip.ip} is the gateway address")
        host_models[att.host] = HostModel(
            name=att.host, iface="eth1", ip=att.ip, gateway=str(vip),
            routes=[o.subnet for o in br.vlans if o.name != v.name and o.vrf == v.vrf],
        )
    return Result(design=design, intent=intent, allocations=Allocations(),
                  switches=switches, hosts=host_models)  # type: ignore[arg-type]
