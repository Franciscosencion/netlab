# netlab user guide

netlab separates **what exists** from **what it should do**:

| | Design | Intent |
| --- | --- | --- |
| Answers | Which devices, which images, how they are cabled | Addressing, ASNs, underlay, overlay, tenants, which host joins which network |
| Edited in | Design tab (canvas) | Intent tab (YAML) |
| Vendor-specific | Yes: platform, image, interface names | No |
| File | `design.yaml` | `intent.yaml` |

The engine combines both into one model per device, renders native configs, and writes a
containerlab topology that runs on Clabernetes (Kubernetes) or plain Docker.

## The web UI

| Tab | What you do there |
| --- | --- |
| **Design** | Add devices, cable them, set role, image and internet access, arrange the drawing |
| **Intent** | Edit the intent YAML; errors point at the exact field |
| **Configs** | Generated config per device, addresses/ASNs/Ethernet segments table, checks, the lab file |
| **Lab** | Deploy, redeploy, destroy; device state; job log; SSH access from Windows |
| **Topology** | The running lab; click a device for a terminal |

The theme picker (top right) switches between Light, Charcoal and Dark brown.

### Design canvas

| Action | How |
| --- | --- |
| Add a device | Arista cEOS / SONiC / Cisco XRd / Linux host buttons |
| Cable two devices | **Connect**, then click two devices (two clicks per cable; press Connect again to stop). The next free port on each side is used; change it in the side panel. |
| Select | Click. Add or remove with Shift-click or Ctrl-click. Drag a box on empty canvas. Ctrl+A selects all. Escape clears. |
| Move | Drag a device; every selected device moves with it |
| Edit several | With several selected, the side panel sets Role, Internet access and MLAG leaf for all of them, or removes them |
| Edit a field | Role changes apply when you pick one; image and port changes apply as you type; a name applies when you leave the field. Clicking elsewhere keeps what you typed; nothing is lost before you save. |
| Zoom | Mouse wheel, the − / + buttons, or + and - keys. Click the percentage for 100%, **Fit** to see everything |
| Pan | Hold Space (or the middle mouse button) and drag |
| Arrange | Lays devices out in tiers: roles in `pools.asn` order, hosts at the bottom under their leaves |
| Delete | Delete key removes the selected devices or link |
| Save | **Save design** or Ctrl+S. Nothing reaches the server until you save. |

Cable colours: blue between switches (fabric), amber between a switch and a host (access).
A globe on a device means internet access is on.

### Topology and terminals

Click a running device to open a terminal: the EOS CLI on cEOS, a shell on Linux hosts. Each
click opens a new tab, so `iedub02-lf01`, `iedub02-lf01 (2)` are separate sessions. **Pop out** moves the active
session into its own window; **Reconnect** opens a fresh session. **Dock bottom / Dock right**
moves the terminal panel; drag the divider to resize. Dock position and size are remembered in
this browser. Wheel zooms the topology, dragging empty space pans it.

### Lab tab

- **Configuration** chooses what the devices boot with:
  - *Generated from intent* (default): every switch gets its full config from design and intent.
  - *None: management and SSH only*: switches boot with their name, the `admin` login, the
    multi-agent routing model and the management API, and nothing else. Only the design is used,
    so the intent does not need to be complete or even valid. Hosts get only their internet
    setting. Use it to configure devices by hand or with your own automation.
- **Deploy** renders the saved design (and intent) and runs `containerlab deploy --reconfigure`.
  Once deployed, the button reads **Redeploy** and asks first: redeploying restarts every device.
- **Destroy** runs `containerlab destroy --cleanup`. On Clabernetes netlab then waits for the
  lab's namespace to disappear; if anything lingers it removes the Topology first (so Clabernetes
  stops rebuilding devices), then the devices and the namespace, and logs what it did.
- The note under the buttons warns when saved changes are not deployed yet.
- **SSH access** gives every device a localhost port; see [INSTALL.md step 10](INSTALL.md#10-ssh-from-windows).
- **Download Ansible inventory** (shown while SSH access is on) gives an inventory for the lab;
  see [Configuring a lab with Ansible](#configuring-a-lab-with-ansible).

## Deleting a lab

**Delete lab**, beside New lab, removes the lab in view: design, intent and every revision. Destroy a
deployed lab first; netlab refuses to delete one that is still deployed, so its devices are never
left running unseen. From the API: `DELETE /api/labs/<lab>` (409 while deployed or while a job runs).

## Built-in guides

Every tab has a guide: press **Guide** at the top right, or F1. Each opens at the start of that
tab's guide (Design, Configs, Lab, Topology), with a section list on the left.

The Intent tab's guide also opens from **Intent guide** beside Save intent. It opens at the
section for the kind of intent you are editing (fabric, branch or campus) and covers how design and
intent fit together, which intent to choose, every field with its default, multihomed hosts,
attachments, and the common errors with their fixes. Each example has a **Copy** button that sets
`design` to the current lab. The examples are tested against the intent model, so they stay valid.

## Branch sites

Start a new lab from **branch-ieork01** to get the Cork medium branch of the Network Infrastructure
Design series: ieork01-wr01/wr02 and ieork01-as01/as02, cabled as in the series, plus test hosts
h1 and h2 on Ethernet1 of each access switch. There are two ways to configure it, and both give
the same configuration:

- **From intent:** deploy with **Configuration: Generated from intent**. netlab builds the
  configs from the `branch` section of the intent.
- **With the series' playbooks:** deploy with **Configuration: None**, turn on SSH access,
  download the inventory, and follow "Trying it in a lab" in the series repository's automation
  README.

A branch intent has a `branch` section instead of `pools`, overlay and tenants. Its fields follow
the series' Ansible data, so a site file reads across directly:

```yaml
spec:
  design: ieork01
  branch:
    site_name: Cork
    vlans:
      - {id: 10, name: corp-users, vrf: corp, subnet: 10.64.16.0/23}
      - {id: 20, name: corp-voice, vrf: corp, subnet: 10.64.18.0/24}
    access_ports: {vlan: 10, voice_vlan: 20}   # data untagged, voice tagged (phone trunk)
  attachments:
    - {host: h1, network: corp-users, ip: 10.64.16.101/23}
```

| Field | Default | Meaning |
| --- | --- | --- |
| `site_name`, `domain_name`, `mgmt_vrf` | `net.example.com`, `mgmt` | Site name in the config header, DNS domain, management VRF |
| `ntp_servers`, `syslog_servers`, `dns_servers` | none | Reached through the management VRF |
| `vlans` | required | id, name, VRF and subnet of each VLAN |
| `access_ports` | required | Data VLAN, and optional voice VLAN, of the user ports |
| `gateway_host`, `router_host_offset` | 1, 1 | VRRP address is host 1; routers follow it, side A first (.2, .3) |
| `vrrp_group`, `vrrp_priority_side_a/b` | 1, 110, 100 | Side A must be higher, so it is the active gateway |
| `stp_priority_side_a/b` | 4096, 8192 | Side A router is the root bridge |
| `wan_router_role`, `access_role` | `wan-router`, `access` | Which design roles are routers and access switches |

How netlab reads the design: side A is the odd-numbered device (wr01), side B the even one.
Links between a WAN router and an access switch become trunks carrying every VLAN. Access switch
ports cabled to a host become user ports. Attached hosts get their address and routes to the rest
of their VRF through the VRRP address.

## Campus sites

Start a new lab from **campus-iedub01** for a single-building campus with a collapsed core:

- **Core pair** (`core`): an MLAG pair, and the anycast gateway (VARP) of every VLAN. The
  gateway is host .1, the core switches .2 and .3. Links between the two form the peer-link.
- **Access switches** (`access`): one LACP port-channel to both cores; ports cabled to hosts
  are user ports, data untagged and voice tagged.
- **WAN routers** (`wan-router`): OSPF area 0 to the core, eBGP to the MPLS provider, iBGP
  between them over loopbacks. Routes from the WAN enter OSPF as one summary (`wan.summary`); the
  campus goes to the WAN as one BGP summary (`site_block`). The core does not summarise.
- **Redundancy**: every WAN router has its own MPLS provider and every external router its own
  ISP. netlab refuses a design where two of them share one.
- **Internet**, `internet: local`: the external firewalls (`external-firewall`) have routed
  links to both cores in OSPF. The external switches (`external-switch`) carry one edge VLAN
  (`edge_vlan`) over a trunk between them; the firewalls and external routers (`external-router`)
  connect to them with routed ports in `edge_subnet` (firewalls first, then routers), so there is
  no Layer 2 loop. The external routers peer iBGP with each other and with the primary firewall
  (the first), with next-hop-self; each learns the default from its own ISP, and the primary
  firewall puts it into OSPF as a type 5 external. Only the campus summary goes out to the ISPs.
  The firewalls are conceptual in the lab: the others in the pair are addressed and in OSPF, with
  no BGP. `internet: backhaul`: no firewalls, external switches, routers or ISPs; the default
  comes over the WAN and the WAN routers put it into OSPF.
- **Lab stand-ins**: `provider` routers play the MPLS providers and `isp` routers the ISPs, each
  listed with its ASN (`wan.providers`, `isps`). Every provider announces `wan.lab_prefixes` (the
  DC and another site); every ISP announces the default and holds the internet test address,
  198.51.100.1 (the providers hold it when backhauled), so a test host keeps reaching it when one
  ISP or provider is down.

Key intent fields: `site_block`, `loopbacks`, `p2p` (all inside the site block), `vlans` (id,
name, subnet), `access_ports`, `asn` (WAN routers), `wan` (`provider_asn`, `summary`,
`lab_prefixes`), `internet`, `internet_asn` (external routers and primary firewall), `isps`,
`edge_vlan`, `edge_subnet`.

## Roles

A device's role decides its tier when you press Arrange, its Ansible group, and, for switches in
intent mode, its ASN. Pick the role from the dropdown, which lists the roles below and any role your intent uses.
Choose Custom… to type any other role.

| Role | Meaning | Code in names | Ansible group |
| --- | --- | --- | --- |
| `external-router` | External router | `er` | `external_router` |
| `external-firewall` | External firewall, facing an untrusted network such as the internet | `ef` | `external_firewall` |
| `external-switch` | External switch | `es` | `external_switch` |
| `wan-router` | WAN router | `wr` | `wan_router` |
| `internal-firewall` | Internal firewall | `if` | `internal_firewall` |
| `core` | Core switch | `cs` | `core_switch` |
| `distribution` | Distribution switch | `ds` | `distribution_switch` |
| `access` | Access switch | `as` | `access_switch` |
| `provider` | MPLS provider router, a lab stand-in (exempt from the naming standard) | | `provider` |
| `isp` | ISP router, a lab stand-in (exempt from the naming standard) | | `isp` |
| `spine` | Spine switch | `sp` | `spine` |
| `leaf` | Leaf switch | `lf` | `leaf` |
| `border-leaf` | Border leaf | `bl` | `border_leaf` |
| `service-leaf` | Service leaf | `sl` | `service_leaf` |

Names that follow the series' compact standard, `<site>-<code><nn>` such as `ieork01-wr01` or
`iedub02-lf01`, set
the role from their code when you rename a device, and put the device in a `site_<site>` group in
the Ansible inventory. The roles and groups match the automation example of the Network
Infrastructure Design series, so its playbooks find devices where they expect them.

### Naming standard

Tick **Series naming standard** on the Design tab, or set `naming: series` in `design.yaml`, to
hold the lab to the series' compact standard. Saving then checks every switch and router: its
name must be `<site>-<code><nn>`, the code must be one of the codes above, and its role must be
the role of that code (`ieork01-as01` must be `access`). Each problem is listed. Linux hosts are
endpoints and keep any name. The branch and data center starting points have the standard on.

Intent mode needs every switch role in `pools.asn`; campus roles are for bare labs until campus
intents exist.

## Design reference (`design.yaml`)

```yaml
apiVersion: netlab.io/v1
kind: Design
metadata:
  name: dc1                    # lowercase, digits, '-'; max 59 characters
defaults:
  ceos: {image: "ceos:4.36.3.2M"}   # per-platform default image
mgmt_gateway: 172.20.20.1      # optional; containerlab management gateway
nodes:
  iedub02-sp01: {platform: ceos, role: spine}
  iedub02-lf01: {platform: ceos, role: leaf, image: "ceos:4.36.3.2M"}
  h1:     {platform: linux, role: host, internet: true}
links:
  - [iedub02-sp01:eth1, iedub02-lf01:eth1]
  - [iedub02-lf01:eth10, h1:eth1]
```

| Field | Meaning |
| --- | --- |
| `platform` | `ceos`, `sonic` (SONiC-VM, bare mode only for now), `xrd` (drawn and deployed, configs not generated yet) or `linux` |
| `role` | Joins the design to the intent. Switch roles must appear in `pools.asn`. |
| `image` | Overrides the platform default for this device |
| `internet` | Default `false`. See [Internet access](#internet-access). |
| `mlag` | Default `false`. Data center leaf in an MLAG pair. See [MLAG leaf pairs](#mlag-leaf-pairs). |
| `ui` | Canvas position, written by the UI |
| `links` | `node:interface` pairs, containerlab names (`eth1` on cEOS, SONiC and Linux, `Gi0-0-0-0` on XRd). Each port can carry one link. |

## Intent reference (`intent.yaml`)

```yaml
apiVersion: netlab.io/v1
kind: FabricIntent
metadata:
  name: dc1
spec:
  design: dc1                       # must equal the design's metadata.name
  pools:
    loopback: 10.0.0.0/24           # Loopback0: router ID, EVPN peering
    vtep: 10.0.1.0/24               # Loopback1 on VTEPs (evpn-vxlan only)
    p2p: 10.255.0.0/22              # one /31 per fabric link
    asn:                            # order = tier order, top first
      spine: 65000                  # one ASN shared by the role
      leaf: 65101-65199             # a range: one ASN per device
  underlay:
    protocol: ebgp
    maximum_paths: 4
    fabric_mtu: 9000
  overlay:
    type: evpn-vxlan                # or: none
    vtep_roles: [leaf]              # default: last role in pools.asn
    route_server_roles: [spine]     # default: first role in pools.asn
    anycast_mac: "00:1c:73:00:00:99"
  tenants:
    - name: blue
      l3vni: 50001
      networks:
        - {name: web, vlan: 10, l2vni: 10010, prefix: 192.168.10.0/24, gateway: 192.168.10.1}
  attachments:
    - {host: h1, network: blue/web, ip: 192.168.10.11/24}
    - {host: h2, network: blue/web, ip: 192.168.10.12/24, lag_id: 20}
```

### Overlay `none` (routed host ports)

Use top-level `networks` instead of `tenants`:

```yaml
  overlay: {type: none}
  networks:
    - {name: h1-net, prefix: 192.168.10.0/24, gateway: 192.168.10.1}
  attachments:
    - {host: h1, network: h1-net, ip: 192.168.10.11/24}
```

The leaf port facing the host becomes a routed interface with the gateway address, and the
prefix is advertised in BGP. Each network can be attached once per leaf.

### Overlay `evpn-vxlan`

- Every VTEP peers in eBGP (multihop, Loopback0) with every route server; route servers keep
  the next hop unchanged.
- Every VTEP gets every tenant: VLANs, SVIs with the anycast gateway, VRFs, VLAN-to-VNI and
  VRF-to-VNI mappings, symmetric IRB.
- RD is `router-id:VNI`; route target is `VNI:VNI` for both L2 and L3 VNIs.
- Hosts are named `tenant/network` in attachments. Hosts only get routes to other networks of
  their own tenant: tenants are isolated by design.
- Checks: VLAN IDs, VNIs (L2 and L3 together) and tenant names must be unique; `pools.vtep` is
  required; overlay roles must exist in `pools.asn`.

### Multihoming

Cable a host to **two or more different leaves** and it becomes an all-active EVPN Ethernet
Segment. Nothing extra goes in the intent.

| Per multihomed host | Value |
| --- | --- |
| Port-Channel on each of its leaves | 10, 11, 12 … in host-name order, or `lag_id` on the attachment |
| ESI | `0000:0000:0000:0000:00NN` (NN = Port-Channel number) |
| ES-import route target | `00:00:00:00:00:NN` |
| LACP system ID | `0000.0000.00NN` (both leaves look like one switch to the host) |
| Host side | `bond0`, 802.3ad, fast LACP, over its member links |

Rejected: multihoming without `evpn-vxlan`, two links from one host to the same leaf, a
multihomed host cabled to a non-VTEP, two hosts with the same `lag_id`.

### MLAG leaf pairs

MLAG is chosen in the design, pair by pair: set `mlag: true` on two leaves (the **MLAG leaf**
checkbox on the Design tab) and cable them to each other; those links become the peer-link.
Leaves without it keep EVPN multihoming, so a fabric can mix both. Examples:
`examples/evpnmlag` (two MLAG pairs) and `examples/evpnmix` (one MLAG pair, one EVPN multihoming
pair).

| Per pair | Value |
| --- | --- |
| Peer-link | Port-Channel1000 over the leaf-to-leaf links, trunk group `mlagpeer` |
| MLAG session | VLAN 4094, a /31 from `pools.p2p` after the fabric links; domain `<leafA>-<leafB>` |
| Underlay | VLAN 4093, the next /31, iBGP between the two leaves (next-hop-self) |
| ASN | one per pair from the leaf range |
| VTEP | one shared Loopback1 address (the first leaf's offset); `vxlan virtual-router encapsulation mac-address mlag-system-id` |
| Dual-homed host | Port-Channel N with `mlag N` on both leaves (N as above), `bond0` on the host |

Rejected: an MLAG leaf that is not a VTEP, an MLAG leaf with no MLAG peer cabled to it or with
two, a host on an MLAG leaf dual-homed anywhere but its pair, a `p2p` pool with no room for the
peerings. Two unmarked leaves cabled together keep an ordinary routed fabric link. In the lab,
MLAG leaves get the `netlab-mlag-replies` event handler (TROUBLESHOOTING.md).

### Layer 2 EVPN multicast

`multicast.l2` on an EVPN-VXLAN fabric turns on selective Layer 2 multicast (RFC 9251, RFC 9572).
Example: `examples/evpnmcast`, the lab of the Layer 2 EVPN multicast article (two spines, four
VTEPs, two all-active Ethernet Segments, VLAN 10 / VNI 10010, underlay group 232.1.1.10).

```yaml
multicast:
  l2:
    underlay_pool: 232.1.1.0/24     # default; VLAN n -> host offset n (VLAN 10 -> 232.1.1.10)
tenants:
  - name: VRF10
    multicast:
      loopback_pool: 10.255.10.0/27 # Loopback10 per VTEP in VRF10: the IGMP querier address
      loopback_id: 10               # default; unique per VRF, 3 or higher
```

| Generated | Where |
| --- | --- |
| `router multicast` / `ipv4` / `routing` | every switch |
| `pim ipv4 sparse-mode` | every fabric link (PIM-SSM trees, no RP: 232.0.0.0/8 is SSM) |
| `vxlan vlan N multicast group G` | every VTEP, per VLAN |
| `redistribute igmp` under `router bgp` / `vlan N` | every VTEP (SMET, Join-Sync, Leave-Sync, S-PMSI) |
| `ip igmp snooping vlan N querier` and `querier address` | every VTEP: the VLAN's VRF loopback (Loopback10 in that VRF) |

A network can set `underlay_group` to choose its group. Rejected: a pool outside 232.0.0.0/8, a
pool with no host offset for a VLAN, two VLANs on one group, `multicast.l2` without
`evpn-vxlan`, a tenant without `multicast.loopback_pool`, and MLAG pairs without `pools.mlag_vtep`.

With MLAG leaf pairs (example `examples/evpnmcastmix`), following Arista's Multicast EVPN MLAG
design: each leaf keeps its own Loopback1 as `vxlan source-interface` and roots its own PIM-SSM
tree; the pair shares Loopback2 from `pools.mlag_vtep` as `vxlan mlag source-interface`; RDs stay
unique per leaf; routes from the MLAG peer get `set origin incomplete` (RM-MLAG-PEER-IN), so the
spines reach each leaf's own VTEP over its own uplinks. MLAG syncs IGMP state, both leaves send
SMET routes, and the pair splits the underlay groups so a host gets one copy. MLAG pairs without
multicast keep one shared Loopback1, as before.

### Layer 3 EVPN multicast (OISM)

`multicast.irb` plus a `multicast` block on each VRF that routes multicast (RFC 9625). Example:
`examples/evpnoism`, the OISM lab of the Layer 3 EVPN multicast article.

```yaml
multicast:
  irb:
    underlay_pool: 232.1.0.0/24        # default; n-th multicast VRF -> host offset n
tenants:
  - name: VRF10
    l3vni: 10
    multicast:
      underlay_group: 232.1.1.1        # optional, else from the pool
      loopback_pool: 10.255.10.0/27    # Loopback10 per VTEP in the VRF (shared with the L2 querier)
```

| Generated on every VTEP | Why |
| --- | --- |
| `evpn multicast` under `router bgp` / `vrf` | creates the SBD (reusing the VRF's L3 VNI, RD and RT); SMET routes go in the SBD |
| `vxlan vrf NAME multicast group G` | one underlay SSM group per VRF |
| `router multicast` / `vrf NAME` / `ipv4` / `routing` | multicast routing in the VRF |
| `ip igmp`, `pim ipv4 local-interface Loopback10` on each SVI of the VRF | the SVIs use the anycast virtual address, so IGMP and PIM use the VRF loopback |
| `pim ipv4 sparse-mode` on the SVIs, MLAG pairs only | one peer routes into each VLAN (Arista Multicast EVPN MLAG) |

No `software-forwarding sfe`: SFE is the default from EOS 4.35.2F (older images need it under
`router multicast`). A VLAN group from `multicast.l2` takes precedence over its VRF's group. Hosts
on multicast networks get `ip route add 224.0.0.0/4 dev <bond0|eth1>`. Rejected: a tenant
`multicast` without `multicast.irb`, `multicast.irb` with no tenant using it, a group outside
232.0.0.0/8, a VRF and a VLAN on the same group.

## Allocation rules

All allocation is deterministic: the same files always give the same addresses.

| What | Rule |
| --- | --- |
| Order | Switches by tier (order of roles in `pools.asn`), then natural name order (`lf2` before `lf10`) |
| Loopback0 | Next host address of `pools.loopback` in that order: iedub02-sp01 10.0.0.1, iedub02-sp02 .2, iedub02-lf01 .3 … |
| VTEP (Loopback1) | Same host offset as Loopback0 in `pools.vtep`: 10.0.0.3 → 10.0.1.3 |
| Fabric /31s | Links sorted by upper-tier device, then lower; the upper-tier end gets the even address |
| ASNs | A number is shared by the role; a range gives one per device in name order |

Allocations are recomputed on every render. Adding a device can shift addresses of devices that
sort after it.

## SONiC

SONiC nodes run community SONiC as a VM inside the container (containerlab kind `sonic-vm`,
built with srl-labs/vrnetlab). For now they deploy in **bare mode** only: SONiC boots its own
default configuration, with management and SSH, login `admin`/`admin`, and you configure the rest
by hand. That is the way to learn its CLI (`show interfaces status`, `config ...`, `vtysh` for
FRR) and its `config_db.json` before netlab renders it from intent.

| Item | Value |
| --- | --- |
| Image | `kind-registry:5000/sonic-vm:latest`, built with `scripts/build-sonic-image.sh` (docs/INSTALL.md) |
| Ports | `eth1` = Ethernet0, `eth2` = Ethernet4, `eth3` = Ethernet8 (steps of 4) |
| Access | SSH only (Lab tab, SSH access): the web terminal cannot reach a VM inside its container. Boot takes a minute or two |
| Ansible | group `sonic`, SSH with admin/admin and sudo |
| Resources | 2 vCPU and 4 GB inside the VM; the cluster reserves 500m and 4Gi per SONiC pod |

Example: `examples/sonic1`, two SONiC leaves under a cEOS spine with a host on each leaf.

## Linux hosts

Hosts run the **netlab-host** image (`kind-registry:5000/netlab-host:1.0`): Alpine with bash,
iproute2, ping, tcpdump, iperf (2.x, for multicast tests), iperf3, curl and an SSH server
(admin/admin). About 20 MB, so many hosts stay cheap. `scripts/c9s-cluster.sh` builds it and pushes
it to the kind registry; to rebuild by hand, run `scripts/build-host-image.sh`. A design can still
set another image per host or under `defaults.linux.image`.

## Internet access

Every cEOS runs its management interface in VRF `mgmt`, with SSH and eAPI enabled there:
netlab's config moves Management0 into the VRF with `vrf mgmt keep-ip-addresses`, so it keeps the
address containerlab gives it, and adds the management default route inside the VRF. containerlab's management default route therefore stays in that VRF,
and the default VRF carries only what the lab's routing puts there. It is the same VRF the
series' templates use for NTP, syslog and DNS.

Per device, off by default, set in the Design side panel.

| | Off | On |
| --- | --- | --- |
| Linux host attached to a network in the intent | Default route through the network's anycast gateway (the VTEP SVI), so all its traffic goes into the fabric. kind's pod and service ranges (10.244/16, 10.96/12), 172.16/12 and 100.64/10 stay on the management network, so terminals, SSH and Kubernetes keep working. | Keeps its default route through the management network |
| Other Linux hosts | Keep 10/8, 172.16/12 and 100.64/10 through the management network and drop the default route: public addresses become unreachable | Keeps its default route through the management network |
| cEOS | No default route in the default VRF: Management0 lives in VRF `mgmt`, so its default route never competes with BGP or OSPF defaults | `ip route 0.0.0.0/0 egress-vrf mgmt <mgmt_gateway>`, DNS 1.1.1.1 and 8.8.8.8 through VRF mgmt |

## Configuring a lab with Ansible

Deploy with **Configuration: None**, turn on **SSH access**, and download the inventory. It points
Ansible at each device's SSH forward on this machine, so run Ansible inside WSL:

```bash
cd ~/netlab-repo && source .venv/bin/activate    # Ubuntu refuses pip outside a virtual environment
pip install ansible-core paramiko      # paramiko is the SSH library network_cli uses
ansible-galaxy collection install arista.eos ansible.netcommon
ansible -i dc1-inventory.yml eos -m arista.eos.eos_command -a "commands='show version'"
```

| Inventory part | Contents |
| --- | --- |
| `eos` group | cEOS devices; `ansible.netcommon.network_cli`, `arista.eos.eos`, `admin`/`admin`, enable mode, host keys not checked |
| `linux_hosts` group | Linux hosts over SSH (the netlab-host image runs one, admin/admin) |
| one group per role | the series' names for known roles (`wan_router`, `access_switch`, …), the role itself for others |
| one group per site | `site_<site>` for devices named `<site>-<code><nn>` |
| each host | `ansible_host: 127.0.0.1` and its own `ansible_port` |

The inventory carries the lab's default credentials: keep it to the lab. Ports stay the same for
a lab across redeploys, so the file stays valid; download it again after adding devices.

## CLI

The UI and the CLI use the same engine.

```bash
netlab validate examples/evpnmh          # checks, prints allocations
netlab render   examples/evpnmh          # writes examples/evpnmh/build/
netlab deploy   examples/evpnmh --runtime c9s --image ceos=kind-registry:5000/ceos:4.36.3.2M
netlab destroy  examples/evpnmh --runtime c9s
netlab serve [--host 127.0.0.1] [--port 8080] [--home ~/.netlab] [--fake-runtime]
```

Exit codes: 2 invalid input or design/intent mismatch, 3 lint problems.
