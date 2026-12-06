"""Cross-device sanity checks on the resolved models."""
from __future__ import annotations

from .engine import Result


def lint(result: Result) -> list[str]:
    problems: list[str] = []

    owner: dict[str, str] = {}
    for dev in result.switches.values():
        for i in dev.interfaces:
            if i.ip is None:
                continue
            ip = str(i.ip.ip)
            if i.name in ("Loopback1", "Loopback2") and dev.mlag and owner.get(ip) == f"{dev.mlag.peer}:{i.name}":
                continue  # the two leaves of an MLAG pair share one VTEP address
            if ip in owner:
                problems.append(f"duplicate IP {ip} on {owner[ip]} and {dev.name}:{i.name}")
            owner[ip] = f"{dev.name}:{i.name}"
    for h in result.hosts.values():
        ip = str(h.ip.ip)
        if ip in owner:
            problems.append(f"duplicate IP {ip} on {owner[ip]} and {h.name}")
        owner[ip] = h.name

    for dev in result.switches.values():
        my_ips = {str(i.ip.ip) for i in dev.interfaces if i.ip is not None}
        for n in [*dev.bgp_neighbors, *dev.evpn_neighbors]:
            peer = result.switches.get(n.peer_node)
            if peer is None:
                problems.append(f"{dev.name}: BGP neighbor {n.ip} points at unknown {n.peer_node}")
                continue
            if n.asn != peer.asn:
                problems.append(f"{dev.name}: neighbor {n.ip} remote-as {n.asn}, peer has {peer.asn}")
            if n.ip not in {str(i.ip.ip) for i in peer.interfaces if i.ip is not None}:
                problems.append(f"{dev.name}: neighbor {n.ip} is not an address on {peer.name}")
            back = [m for m in [*peer.bgp_neighbors, *peer.evpn_neighbors] if m.ip in my_ips]
            if not back:
                problems.append(f"{dev.name} -> {peer.name}: session not configured on {peer.name}")
            elif back[0].asn != dev.asn:
                problems.append(f"{peer.name}: neighbor {back[0].ip} remote-as {back[0].asn}, expected {dev.asn}")
    return problems
