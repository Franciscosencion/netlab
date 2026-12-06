"""Turn engine results into files: startup configs, containerlab topology, allocations."""
from __future__ import annotations

from pathlib import Path

import yaml
from jinja2 import Environment, PackageLoader, StrictUndefined

from .engine import Result, natural
from .models import Design
from .platforms import PLATFORMS

DEFAULT_CREDS = {"username": "admin", "password": "admin"}

_env = Environment(
    loader=PackageLoader("netlab", "templates"),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
    keep_trailing_newline=True,
)


def render_configs(result: Result, creds: dict | None = None) -> dict[str, str]:
    creds = creds or DEFAULT_CREDS
    out = {}
    for name, dev in result.switches.items():
        plat = PLATFORMS[dev.platform]
        tpl = _env.get_template(f"{plat.templates}/{getattr(dev, 'template', 'main')}.j2")
        out[name] = tpl.render(dev=dev, creds=creds)
    return out


# Internet off: keep private ranges (cluster services, pod network, kind network) through the
# management gateway and drop the default route, so only public addresses become unreachable.
NO_INTERNET = (
    "sh -c 'gw=$(ip route show default | awk \"{print \\$3; exit}\"); [ -n \"$gw\" ] || exit 0; "
    "for p in 10.0.0.0/8 172.16.0.0/12 100.64.0.0/10; do ip route replace $p via $gw dev eth0; done; "
    "ip route del default'"
)


# Kubernetes ranges a host keeps through the management network when its default route goes into
# the fabric: kind's pod and service networks, the Docker/kind and carrier-grade NAT ranges. Not all
# of 10.0.0.0/8, which would also catch the fabric's own addresses (VTEP and querier loopbacks).
MGMT_KEEP = ("10.244.0.0/16", "10.96.0.0/12", "172.16.0.0/12", "100.64.0.0/10")


def fabric_default(gateway: str, iface: str) -> str:
    """Default route through the fabric's anycast gateway; cluster ranges stay on eth0."""
    keep = " ".join(MGMT_KEEP)
    return (
        "sh -c 'm=$(ip route show default dev eth0 | awk \"{print \\$3; exit}\"); "
        f"if [ -n \"$m\" ]; then for p in {keep}; do ip route replace $p via $m dev eth0; done; fi; "
        f"ip route replace default via {gateway} dev {iface}'"
    )


def linux_exec(result: Result, node: str) -> list[str]:
    cmds = host_exec(result, node) if node in result.hosts else []
    if result.design.nodes[node].internet:
        return cmds  # default route stays on the management network
    if node in result.hosts:
        h = result.hosts[node]
        cmds.append(fabric_default(h.gateway, h.iface))
    else:
        cmds.append(NO_INTERNET)
    return cmds


def host_exec(result: Result, host: str) -> list[str]:
    h = result.hosts[host]
    cmds = []
    if h.members:
        cmds.append(f"ip link add {h.iface} type bond mode 802.3ad lacp_rate fast miimon 100")
        cmds += [f"ip link set {m} down" for m in h.members]
        cmds += [f"ip link set {m} master {h.iface}" for m in h.members]
        cmds += [f"ip link set {m} up" for m in h.members]
        cmds.append(f"ip link set {h.iface} up")
    cmds.append(f"ip addr add {h.ip} dev {h.iface}")
    cmds += [f"ip route add {r} via {h.gateway}" for r in h.routes]
    if h.multicast:
        cmds.append(f"ip route add 224.0.0.0/4 dev {h.iface}")
    return cmds


def clab_topology(result: Result, image_overrides: dict[str, str] | None = None) -> dict:
    d = result.design
    nodes: dict[str, dict] = {}
    for name in sorted(d.nodes, key=natural):
        nd = d.nodes[name]
        plat = PLATFORMS[nd.platform]
        entry: dict = {"kind": plat.clab_kind, "image": d.image_for(name, image_overrides)}
        if name in result.switches:
            entry["startup-config"] = f"configs/{name}.cfg"
            entry["enforce-startup-config"] = True
        if nd.platform == "ceos":
            entry["env"] = {"CLAB_MGMT_VRF": MGMT_VRF}
        if nd.platform == "linux":
            cmds = linux_exec(result, name)
            if cmds:
                entry["exec"] = cmds
        nodes[name] = entry
    links = [{"endpoints": [str(l.a), str(l.b)]} for l in d.links]
    return {"name": d.metadata.name, "topology": {"nodes": nodes, "links": links}}


# ---------------------------------------------------------------- bare mode

# containerlab puts cEOS management in this VRF, so its default route never competes with the
# lab's routing; the same VRF the series' templates use for NTP, syslog and DNS
MGMT_VRF = "mgmt"

BARE_PLATFORMS = {"ceos"}  # platforms with a bare template; others boot with their defaults


def render_bare(design: Design, creds: dict | None = None) -> dict[str, str]:
    """Minimal configs from the design alone: name, login, management API. No intent needed."""
    creds = creds or DEFAULT_CREDS
    tpl = _env.get_template("ceos/bare.j2")
    return {
        name: tpl.render(
            name=name, creds=creds, internet=nd.internet, mgmt_gateway=str(design.mgmt_gateway)
        )
        for name, nd in design.nodes.items()
        if nd.platform in BARE_PLATFORMS
    }


def bare_topology(design: Design, image_overrides: dict[str, str] | None = None) -> dict:
    nodes: dict[str, dict] = {}
    for name in sorted(design.nodes, key=natural):
        nd = design.nodes[name]
        plat = PLATFORMS[nd.platform]
        entry: dict = {"kind": plat.clab_kind, "image": design.image_for(name, image_overrides)}
        if nd.platform in BARE_PLATFORMS:
            entry["startup-config"] = f"configs/{name}.cfg"
            entry["enforce-startup-config"] = True
        if nd.platform == "ceos":
            entry["env"] = {"CLAB_MGMT_VRF": MGMT_VRF}
        if nd.platform == "linux" and not nd.internet:
            entry["exec"] = [NO_INTERNET]
        nodes[name] = entry
    links = [{"endpoints": [str(l.a), str(l.b)]} for l in design.links]
    return {"name": design.metadata.name, "topology": {"nodes": nodes, "links": links}}


def write_bare(design: Design, out_dir: Path, image_overrides: dict[str, str] | None = None) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "configs").mkdir(exist_ok=True)
    for name, text in render_bare(design).items():
        (out_dir / "configs" / f"{name}.cfg").write_text(text)
    topo_path = out_dir / f"{design.metadata.name}.clab.yml"
    topo_path.write_text(yaml.safe_dump(bare_topology(design, image_overrides), sort_keys=False, width=120))
    return topo_path


def write_lab(
    result: Result, out_dir: Path, image_overrides: dict[str, str] | None = None
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "configs").mkdir(exist_ok=True)
    for name, text in render_configs(result).items():
        (out_dir / "configs" / f"{name}.cfg").write_text(text)
    topo_path = out_dir / f"{result.design.metadata.name}.clab.yml"
    topo_path.write_text(
        yaml.safe_dump(clab_topology(result, image_overrides), sort_keys=False, width=120)
    )
    (out_dir / "allocations.yaml").write_text(
        yaml.safe_dump(result.allocations.as_dict(), sort_keys=False)
    )
    return topo_path
