# Changelog

## 0.27.1
- Opening a lab whose design has a device netlab cannot generate configs for (SONiC, XRd) selects
  Configuration "None: management and SSH only" on the Lab tab. The device panel and the engine's
  error say to deploy in that mode.

## 0.27.0
- New platform **SONiC** (containerlab kind `sonic-vm`, community SONiC as a VM built with
  srl-labs/vrnetlab). Bare mode for now: it boots SONiC's default config with SSH (admin/admin);
  configs from intent come later. Ports map eth1 to Ethernet0, eth2 to Ethernet4 and so on. A
  SONiC button on the Design tab, an Ansible group `sonic`, and a clear message that the web
  terminal cannot reach a VM (use SSH).
- `scripts/build-sonic-image.sh` builds the image from `sonic-vs.img.gz` and pushes it to the kind
  registry; `c9s-cluster.sh` reserves 500m CPU and 4Gi per SONiC pod.
- New design-only example `sonic1`: two SONiC leaves under a cEOS spine.

## 0.26.2
- A Clabernetes deploy with no Kubernetes config for the user stops with a message that says to
  run `scripts/c9s-cluster.sh` (or `kind export kubeconfig --name c9s`), instead of containerlab's
  bare "no such file" error.

## 0.26.1
- Install guide: a short version at the top with the order (install-tools.sh, reopen the
  terminal, import cEOS, c9s-cluster.sh, netlab), the prerequisites of the cluster step, the
  Ubuntu 22.04+ / Python 3.11+ requirement and the pip upgrade before the editable install.
- `c9s-cluster.sh` checks first that it is not run as root, that docker, kind, kubectl and helm are
  installed, that Docker is reachable and that the cEOS image is imported, and says what to do.
  `install-tools.sh` refuses root too and warns on Ubuntu older than 22.04.

## 0.26.0
- Hosts attached to a network in the intent take their default route through the network's
  anycast gateway (the VTEP SVI) instead of dropping it. Only kind's pod and service ranges,
  172.16/12 and 100.64/10 stay on the management network; 10.0.0.0/8 no longer does, so the
  fabric's own 10.x addresses (VTEP and querier loopbacks) are reached through the fabric. Hosts
  with internet access keep the management default route, and hosts outside the intent keep the
  old policy.

## 0.25.2
- Fixed: MLAG IGMP snooping sync also uses TCP port 5541, whose replies the pod's firewall dropped
  too. The `netlab-mlag-replies` handler now lets in replies from 4432, 5541 and 50007.

## 0.25.1
- Fixed: IGMP snooping state was not synced between MLAG peers in Clabernetes. The sync runs over
  TCP port 50007 and the pod's firewall dropped its replies, as with MLAG's port 4432. The
  `netlab-mlag-replies` event handler on MLAG leaves and campus cores now lets both in.

## 0.25.0
- The IGMP snooping querier is sourced from a loopback in the tenant VRF (the VRF of the SVIs),
  not the default VRF. A tenant's `multicast.loopback_pool` gives each VTEP that loopback
  (Loopback10 by default, `loopback_id` to change it, unique per VRF); OISM uses the same loopback
  as the SVIs' PIM and IGMP source. `multicast.l2.querier_pool` is gone: `multicast.l2` needs the
  loopback on every tenant.
- Linux hosts run a new small image, netlab-host (Alpine with iperf 2 and 3, tcpdump, iproute2,
  curl, SSH admin/admin; about 20 MB), built and pushed to the kind registry by
  `scripts/c9s-cluster.sh` or `scripts/build-host-image.sh`. The multicast examples no longer need
  internet access to install iperf.

## 0.24.0
- Layer 3 EVPN multicast (OISM, RFC 9625): `multicast.irb` and a `multicast` block per tenant.
  Every VTEP gets `evpn multicast` under the VRF (SBD), a per-VRF underlay SSM group, multicast
  routing in the VRF, and `ip igmp` with `pim ipv4 local-interface` on the VRF's SVIs (a loopback
  in the VRF from the tenant's `loopback_pool`). MLAG pairs add PIM sparse mode on the SVIs and
  use the per-leaf VTEP and shared Loopback2 from 0.23.0.
- Hosts on multicast networks route 224.0.0.0/4 out of their fabric interface.
- New example `evpnoism`: the OISM lab of the Layer 3 EVPN multicast article.

## 0.23.0
- Layer 2 EVPN multicast on MLAG leaf pairs, after Arista's Multicast EVPN MLAG design: each leaf
  keeps its own VTEP (Loopback1, roots its PIM-SSM tree), the pair shares Loopback2 from the new
  `pools.mlag_vtep` as `vxlan mlag source-interface`, and routes from the MLAG peer get origin
  incomplete so the spines reach each leaf's VTEP directly. MLAG without multicast is unchanged.
- New example `evpnmcastmix`: receiver on an MLAG pair, source on an EVPN Ethernet Segment.

## 0.22.0
- Layer 2 EVPN multicast: `multicast.l2` on an EVPN-VXLAN fabric. PIM sparse mode on every fabric
  link with `router multicast` (PIM-SSM underlay trees), and on each VTEP a per-VLAN underlay SSM
  group (`vxlan vlan N multicast group`), `redistribute igmp` (SMET, Join-Sync, Leave-Sync,
  S-PMSI) and an IGMP snooping querier on Loopback10 or Loopback0.
- New example `evpnmcast`: the lab of the Layer 2 EVPN multicast article (ASNs, loopbacks, VTEP
  and querier addresses, VLAN 10 / VNI 10010, VRF10 / VNI 10, group 232.1.1.10).
- Not yet with MLAG leaf pairs. Intent guide and user guide cover it.

## 0.21.0
- MLAG is chosen per leaf pair in the design: an **MLAG leaf** checkbox on the Design tab
  (`mlag: true` on the node). Two ticked leaves cabled to each other form a pair; unticked leaves
  keep EVPN multihoming, so one fabric can mix both. Replaces `overlay.dual_homing` from 0.20.0.
- The canvas marks MLAG leaves with a badge and draws peer-links dashed; the link panel names them.
- Clear errors for a ticked leaf with no peer, a ticked leaf that is not a VTEP, and a host
  dual-homed from an MLAG leaf to a leaf outside its pair.
- New example `evpnmix` (one MLAG pair, one EVPN multihoming pair); browser check `ui_mlag`.
- Proven on a cluster: MLAG pairs, EVPN multihoming beside them, bridging and routing between hosts.

## 0.20.0
- EVPN-VXLAN with MLAG: `overlay.dual_homing: mlag`. Leaves cabled to each other form a pair:
  peer-link Port-Channel1000, MLAG on VLAN 4094, iBGP underlay on VLAN 4093 (both /31s from
  `pools.p2p`), one ASN and one shared VTEP address per pair, and `mlag N` port-channels for
  dual-homed hosts. The default stays EVPN all-active multihoming.
- New example `evpnmlag` (2 spines, two leaf pairs, two dual-homed hosts and one single-homed).
- Lint accepts the shared VTEP address of a pair; the Intent guide and user guide cover MLAG.

## 0.19.0
- Delete lab: a button beside New lab removes the lab in view (design, intent, revisions) after a
  confirmation, then opens the next lab, or New lab when none is left.
- The server refuses to delete a deployed lab (destroy it first) or one with a job running, and
  stops its SSH forwards when it deletes.

## 0.18.0
- Guides for every tab: Design (devices, cabling, selection, side panel, roles, naming standard,
  saving, keys), Configs (generation, checks, summary table, reading a config), Lab (deploying,
  runtime and configuration, device states, redeploy and destroy, SSH, Ansible, failed deploys)
  and Topology (live map, terminals, docking, keys). A Guide button in the header and F1 open the
  guide for the tab in view; one dialog serves them all.
- A test checks that every guide's section list leads to a section and covers them all.

## 0.17.0
- Intent guide: a help dialog on the Intent tab (button or F1), opening at the section for the
  intent being edited. It explains how design and intent fit together, which intent to choose,
  every field of the fabric, branch and campus intents with defaults, multihomed hosts,
  attachments, checking and common errors, and what is planned. Examples copy with the lab's
  name, and a test validates them against the model.
- The Intent tab's side panel lists the three intent kinds and opens the guide.

## 0.16.1
- Fixed: Management0 stayed in the default VRF, because containerlab's CLAB_MGMT_VRF does not
  move it when the startup config is enforced. Every cEOS config now moves it with
  `vrf mgmt keep-ip-addresses` (keeping containerlab's address) and adds the management default
  route inside VRF mgmt.

## 0.16.0
- cEOS management moves to VRF `mgmt` (containerlab `CLAB_MGMT_VRF`), with SSH and eAPI enabled
  there. containerlab's management default route no longer sits in the default VRF, where it
  beat default routes learned by BGP and kept `default-information originate` from firing.
- Internet access on a cEOS is now a default route through the management VRF
  (`egress-vrf mgmt`), with DNS through it.
- All cEOS templates share one management section (`ceos/mgmt.j2`). The proven fabric configs
  differ from before only by the management VRF lines.

## 0.15.2
- Fixed: campus MLAG stayed Inactive on Clabernetes. The container's firewall dropped MLAG's TCP
  replies (from port 4432), which conntrack in the pod does not mark as established. Core
  switches get an on-boot event handler that lets them in (lab only; proven on the cluster).

## 0.15.1
- `scripts/c9s-cluster.sh` lowers Clabernetes' cEOS resource requests to 250m CPU and 1 GiB
  (override with CEOS_CPU / CEOS_MEM), so big labs such as campus-iedub01 (16 cEOS) schedule on
  one node instead of leaving pods Pending. Troubleshooting covers fixing an existing cluster.

## 0.15.0
- Campus internet edge: firewall pair (ef01/ef02) and external switch pair (es01/es02) between
  the firewalls and the external routers. The external switches carry one edge VLAN over a
  two-member trunk; firewalls and routers connect with routed ports in `edge_subnet`. iBGP
  between the external routers and from each to the primary firewall; the other firewall is
  conceptual (addressed, in OSPF, no BGP). Each firewall has a routed link to both cores.
- New role external-switch, code `es`, Ansible group external_switch.

## 0.14.0
- Campus WAN and internet with true redundancy: each WAN router on its own MPLS provider and
  each external router on its own ISP, with an ASN per provider and ISP (`wan.providers`,
  `isps`). netlab refuses two edge routers on one upstream.
- Local internet with two external routers: iBGP full mesh of the firewall and external
  routers (next-hop-self on the routers); the ISPs originate the default, and only the campus
  summary goes out to them.
- campus-iedub01 now has mpls-a/mpls-b, isp-a/isp-b and er01/er02; new `isp` role.
- Fixed: a route-map used toward an ISP is always defined on that device.

## 0.13.0
- Campus intent (collapsed core, single building): MLAG core pair with anycast gateways, access
  switches on one port-channel to both cores, OSPF area 0, WAN routers with eBGP to the MPLS
  provider and iBGP between them, BGP -> OSPF as one summary and the campus to the WAN as one
  BGP summary. Internet local (external firewall and router, default by iBGP, type 5 into OSPF)
  or backhauled over the WAN.
- New starting point campus-iedub01, with a provider router standing in for MPLS and an
  internet test address; `provider` role, exempt from the naming standard.
- Configs tab summarises campus devices: loopback, BGP AS, links and gateways.

## 0.12.0
- Naming check: `naming: series` in a design (the Series naming standard box on the Design tab)
  rejects switch and router names that are not `<site>-<code><nn>` with a known code, or whose
  role is not the role of their code, and lists each problem. Off by default; Linux hosts exempt.
- Renaming a device to a non-standard name warns at once while the standard is on.
- The branch and data center starting points have the standard on.
- Design save errors read without the validator's "Value error" prefix.

## 0.11.0
- Data center roles get the series' compact codes: spine (sp), leaf (lf), and new border leaf
  (bl) and service leaf (sl), each with its Ansible group.
- The data center examples (phase0, evpn1, evpnmh) follow the naming standard: iedub02-sp01/02
  and iedub02-lf01/02. The configs proven on the cluster differ only in the names; the golden
  tests were renamed, not regenerated.
- Labs created from the examples before this version keep their names.

## 0.10.0
- Branch intent: a `branch` section in the intent generates the medium branch of the Network
  Infrastructure Design series (VLANs in VRFs, VRRP gateways on the WAN routers, rapid-pvst with
  side A as root, trunks, phone-trunk user ports). Field names follow the series' Ansible data.
- The output matches the series' EOS templates line for line; tests compare against configs
  rendered by the series' own example, so netlab and the playbooks build the same branch.
- branch-ieork01 now has an intent: deploy it from intent, or bare and configured with Ansible.
- Configs tab shows side, VRRP and STP priorities and gateways for branch devices.

## 0.9.0
- New starting point, branch-ieork01: the Cork medium branch of the Network Infrastructure
  Design series, with the series' names and cabling and a test host on each access switch.
  It has no intent: deploy it with Configuration None and configure it with the series' playbooks.
- Examples can be design only; a new lab from one starts with a blank intent.

## 0.8.2
- Roles for the rest of the series' compact codes: external router (er), external firewall (ef)
  and internal firewall (if). Arrange stacks them from the untrusted edge down: er, ef, wr, if,
  core, distribution, access.

## 0.8.1
- Role is a dropdown: the catalogue roles with their meaning, roles the intent uses, and Custom…
  for anything else. With several devices selected it shows Mixed roles until you pick one.
- Lab tab: the job log has a fixed height and scrolls inside its box, so it no longer runs over
  the SSH section. containerlab's colour codes are removed from the log.

## 0.8.0
- Fixed: an unsaved role, image, port or name edit was lost when you clicked another device.
  Fields now apply as you type, and pending edits are committed before the selection changes.
- Role catalogue aligned with the series naming standard: WAN router (wr), core (cs),
  distribution (ds), access (as), plus spine and leaf. Suggestions show each role's meaning,
  compact names (`ieork01-wr01`) set the role, and Arrange stacks roles in tier order.
- Ansible inventory uses the series' group names (`wan_router`, `access_switch`, …) and adds
  `site_<site>` groups for compact names.
- New devices are placed in a free spot instead of on top of each other.

## 0.7.0
- Deploy without configuration: **Configuration: None** boots switches with only their name,
  login, routing model and management API, from the design alone (the intent is not used).
- Ansible inventory download for a running lab, pointing at each device's SSH forward:
  `eos` group with `network_cli` and `arista.eos.eos`, Linux hosts, one group per role.
- The browser rechecks the UI files on every load, so an update can no longer leave stale
  JavaScript running (the cause of Destroy appearing to do nothing after an update).

## 0.6.0
- Themes: Light, Charcoal, Dark brown; terminals and pop-out windows follow the theme.
- Destroy on Clabernetes is verified: waits for the lab namespace to go, removes a leftover
  Topology, devices and namespace if needed, logs what it found, fails if anything remains.
- SSH forwards stop before a destroy.
- Deploy on a running lab reads **Redeploy** and asks first.

## 0.5.0
- Design canvas: multi-select (Shift/Ctrl-click, box select, Ctrl+A), group drag, bulk role and
  internet edits, zoom (wheel, buttons, keys) and pan (Space or middle drag), Fit.
- Topology: zoom and pan; terminal panel docks right or bottom with a resizable divider,
  remembered per browser; view re-fits on layout changes unless you zoomed.
- Per-device internet access (off by default). Hosts keep private ranges through the management
  network and drop the default route; cEOS gets a default route and DNS when on.

## 0.4.0
- Topology tab with terminals in the browser: tabbed sessions, several per device, pop-out
  windows, reconnect. PTY bridge over WebSocket; `kubectl exec` on Clabernetes.
- SSH from Windows: stable localhost port per device, `kubectl port-forward` supervisor,
  SSH-server check, downloadable SSH config.

## 0.3.0
- EVPN all-active multihoming: a host cabled to two or more leaves gets a Port-Channel, ESI,
  ES-import route target and LACP system ID derived from its LAG number; the host bonds with
  802.3ad. Optional `lag_id`. Proven with the `evpnmh` reference lab, including failover.

## 0.2.0
- Web UI and API (Starlette): labs, design canvas, intent editor, configs view, deploy/destroy
  jobs with logs, live device status, simulated runtime for demos.
- File store with a snapshot per save.

## 0.1.0
- Intent engine: design and intent models, deterministic allocation, eBGP underlay, routed host
  ports, EVPN-VXLAN tenants with anycast gateway and symmetric IRB, cEOS templates, lint,
  containerlab topology output, CLI. Golden tests against the `phase0` and `evpn1` labs.
