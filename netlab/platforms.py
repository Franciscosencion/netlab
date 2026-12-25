"""Platform catalogue: everything vendor-specific that is not a template."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Platform:
    name: str
    clab_kind: str
    default_image: str
    iface_pattern: str  # how links name ports in the design (containerlab names)
    is_switch: bool
    templates: str | None  # template directory, None = no config rendering yet
    vm: bool = False  # a VM inside the container (vrnetlab): no CLI through exec, use SSH

    def native_iface(self, iface: str) -> str:
        """Map a containerlab interface name (eth1) to the NOS name (Ethernet1)."""
        if self.name == "ceos":
            return "Ethernet" + re.fullmatch(r"eth(\d+)", iface).group(1)  # type: ignore[union-attr]
        if self.name == "sonic":
            # containerlab sonic-vm: eth1 -> Ethernet0, eth2 -> Ethernet4, ... (steps of 4 lanes)
            n = int(re.fullmatch(r"eth(\d+)", iface).group(1))  # type: ignore[union-attr]
            return f"Ethernet{(n - 1) * 4}"
        if self.name == "xrd":
            # containerlab XRd names: Gi0-0-0-0 -> GigabitEthernet0/0/0/0
            return "GigabitEthernet" + iface[2:].replace("-", "/")
        return iface

    def iface_sort_key(self, iface: str):
        return tuple(int(x) for x in re.findall(r"\d+", iface))


PLATFORMS: dict[str, Platform] = {
    "ceos": Platform(
        name="ceos",
        clab_kind="arista_ceos",
        default_image="ceos:4.36.3.2M",
        iface_pattern=r"eth[1-9]\d*",
        is_switch=True,
        templates="ceos",
    ),
    "xrd": Platform(
        name="xrd",
        clab_kind="cisco_xrd",
        default_image="ios-xr/xrd-control-plane:latest",
        iface_pattern=r"Gi0-0-0-\d+",
        is_switch=True,
        templates=None,  # Phase 3
    ),
    "sonic": Platform(
        name="sonic",
        clab_kind="sonic-vm",
        # built from sonic-vs.img.gz with srl-labs/vrnetlab: scripts/build-sonic-image.sh
        default_image="kind-registry:5000/sonic-vm:latest",
        iface_pattern=r"eth[1-9]\d*",
        is_switch=True,
        templates=None,  # bare mode for now: boots SONiC's own default config (SSH, management)
        vm=True,
    ),
    "linux": Platform(
        name="linux",
        clab_kind="linux",
        default_image="kind-registry:5000/netlab-host:1.0",  # scripts/build-host-image.sh
        iface_pattern=r"eth[1-9]\d*",
        is_switch=False,
        templates=None,  # hosts are configured with containerlab exec
    ),
}
