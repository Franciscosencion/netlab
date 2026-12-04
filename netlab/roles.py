"""Device roles, aligned with the naming standard of the Network Infrastructure Design series.

Compact hostnames are <site>-<code><nn>, for example ieork01-wr01: site ieork01 (country ie,
city ork, site 01), role code wr, device 01. A role's code ties the name to the role; its Ansible
group matches the series' automation example (wan_router, access_switch).

Codes only appear here once they are confirmed in the series. Roles without a code (spine, leaf)
come from netlab's data center examples.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

COMPACT_NAME = re.compile(r"^(?P<site>[a-z]{2}[a-z]{3}\d{2})-(?P<code>[a-z]{2})(?P<number>\d{2})$")


@dataclass(frozen=True)
class Role:
    role: str          # value stored in the design
    label: str         # shown in the UI
    code: str | None   # two-letter code in compact hostnames
    group: str         # Ansible group in generated inventories
    tier: int          # drawing order for Arrange: lower is higher on the canvas


ROLES: list[Role] = [
    # top to bottom: the untrusted edge first, then the WAN, then the inside
    Role("external-router", "External router", "er", "external_router", 4),
    Role("external-firewall", "External firewall", "ef", "external_firewall", 6),
    Role("external-switch", "External switch", "es", "external_switch", 5),
    Role("wan-router", "WAN router", "wr", "wan_router", 10),
    Role("internal-firewall", "Internal firewall", "if", "internal_firewall", 15),
    Role("core", "Core switch", "cs", "core_switch", 20),
    Role("distribution", "Distribution switch", "ds", "distribution_switch", 30),
    Role("access", "Access switch", "as", "access_switch", 40),
    Role("spine", "Spine switch", "sp", "spine", 20),
    Role("leaf", "Leaf switch", "lf", "leaf", 40),
    Role("border-leaf", "Border leaf", "bl", "border_leaf", 40),
    Role("service-leaf", "Service leaf", "sl", "service_leaf", 40),
    Role("provider", "MPLS provider router (lab)", None, "provider", 2),
    Role("isp", "ISP router (lab)", None, "isp", 2),
    Role("host", "Host", None, "hosts", 90),
]

BY_ROLE = {r.role: r for r in ROLES}
BY_CODE = {r.code: r for r in ROLES if r.code}


def parse_name(name: str) -> dict | None:
    """{'site', 'code', 'number'} for a compact hostname, else None."""
    m = COMPACT_NAME.match(name)
    return m.groupdict() if m else None


def role_for_name(name: str) -> Role | None:
    parts = parse_name(name)
    return BY_CODE.get(parts["code"]) if parts else None


def catalogue() -> list[dict]:
    return [asdict(r) for r in ROLES]


def naming_problems(nodes: dict[str, tuple[str, str]]) -> list[str]:
    """Devices that break the series' compact naming standard, given {name: (platform, role)}.

    Switches and routers must be named <site>-<code><nn> with a known code, and their role
    must be the role of that code. Linux hosts are endpoints and are not checked.
    """
    problems = []
    for name in sorted(nodes):
        platform, role = nodes[name]
        if platform == "linux" or role in ("provider", "isp"):  # endpoints and lab stand-ins are not site devices
            continue
        parts = parse_name(name)
        if parts is None:
            problems.append(f"{name} is not <site>-<code><nn>, such as ieork01-wr01")
            continue
        r = BY_CODE.get(parts["code"])
        if r is None:
            problems.append(f"{name}: '{parts['code']}' is not a role code ({', '.join(sorted(BY_CODE))})")
        elif role != r.role:
            problems.append(f"{name}: '{parts['code']}' is the code of {r.role}, but the role is {role}")
    return problems
