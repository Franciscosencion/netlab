#!/usr/bin/env bash
# EVPN multihoming lab (hand-written reference for netlab's multihomed attachments)
#   2 spines (eBGP underlay + EVPN route servers), 2 leaves (VTEPs), 3 Linux hosts
#   Tenant VRF "blue" (L3VNI 50001), VLAN 10 "web" (VNI 10010), VLAN 20 "app" (VNI 10020)
#
#   h1 192.168.10.11  leaf1 eth10 + leaf2 eth10  VLAN 10  LACP bond, EVPN all-active ESI
#   h2 192.168.10.12  leaf2 eth11                VLAN 10  single-homed
#   h3 192.168.20.13  leaf1 eth11                VLAN 20  single-homed
#
#   Ethernet segment for h1: Port-Channel10 on both leaves
#     ESI 0000:0000:0000:0000:0010, ES-import RT 00:00:00:00:00:10, LACP system-id 0000.0000.0010
#
# Usage:  CEOS_IMAGE=kind-registry:5000/ceos:4.36.3.2M bash evpnmh-lab.sh
set -euo pipefail

CEOS_IMAGE="${CEOS_IMAGE:-ceos:4.36.3.2M}"
LAB_DIR="$HOME/labs/evpnmh"
mkdir -p "$LAB_DIR/configs"
cd "$LAB_DIR"

cat > evpnmh.clab.yml <<EOF
name: evpnmh
topology:
  kinds:
    arista_ceos:
      image: ${CEOS_IMAGE}
  nodes:
    spine1: {kind: arista_ceos, startup-config: configs/spine1.cfg, enforce-startup-config: true}
    spine2: {kind: arista_ceos, startup-config: configs/spine2.cfg, enforce-startup-config: true}
    leaf1:  {kind: arista_ceos, startup-config: configs/leaf1.cfg, enforce-startup-config: true}
    leaf2:  {kind: arista_ceos, startup-config: configs/leaf2.cfg, enforce-startup-config: true}
    h1:
      kind: linux
      image: ghcr.io/hellt/network-multitool
      exec:
        - ip link add bond0 type bond mode 802.3ad lacp_rate fast miimon 100
        - ip link set eth1 down
        - ip link set eth2 down
        - ip link set eth1 master bond0
        - ip link set eth2 master bond0
        - ip link set eth1 up
        - ip link set eth2 up
        - ip link set bond0 up
        - ip addr add 192.168.10.11/24 dev bond0
        - ip route add 192.168.20.0/24 via 192.168.10.1
    h2:
      kind: linux
      image: ghcr.io/hellt/network-multitool
      exec:
        - ip addr add 192.168.10.12/24 dev eth1
        - ip route add 192.168.20.0/24 via 192.168.10.1
    h3:
      kind: linux
      image: ghcr.io/hellt/network-multitool
      exec:
        - ip addr add 192.168.20.13/24 dev eth1
        - ip route add 192.168.10.0/24 via 192.168.20.1
  links:
    - endpoints: ["spine1:eth1", "leaf1:eth1"]
    - endpoints: ["spine1:eth2", "leaf2:eth1"]
    - endpoints: ["spine2:eth1", "leaf1:eth2"]
    - endpoints: ["spine2:eth2", "leaf2:eth2"]
    - endpoints: ["leaf1:eth10", "h1:eth1"]
    - endpoints: ["leaf2:eth10", "h1:eth2"]
    - endpoints: ["leaf2:eth11", "h2:eth1"]
    - endpoints: ["leaf1:eth11", "h3:eth1"]
EOF

# ------------------------------------------------------------------ spines (same as evpn1)

spine() { # name lo0 asn ip_to_leaf1 leaf1_ip ip_to_leaf2 leaf2_ip
cat <<EOF
hostname $1
username admin privilege 15 role network-admin secret admin
!
service routing protocols model multi-agent
!
management api http-commands
   no shutdown
!
ip routing
!
interface Loopback0
   ip address $2/32
!
interface Ethernet1
   no switchport
   mtu 9000
   ip address $4/31
!
interface Ethernet2
   no switchport
   mtu 9000
   ip address $6/31
!
router bgp $3
   router-id $2
   no bgp default ipv4-unicast
   maximum-paths 4
   neighbor UNDERLAY peer group
   neighbor UNDERLAY send-community
   neighbor EVPN peer group
   neighbor EVPN update-source Loopback0
   neighbor EVPN ebgp-multihop 3
   neighbor EVPN send-community extended
   neighbor EVPN next-hop-unchanged
   neighbor 10.0.0.3 peer group EVPN
   neighbor 10.0.0.3 remote-as 65101
   neighbor 10.0.0.4 peer group EVPN
   neighbor 10.0.0.4 remote-as 65102
   neighbor $5 peer group UNDERLAY
   neighbor $5 remote-as 65101
   neighbor $7 peer group UNDERLAY
   neighbor $7 remote-as 65102
   !
   address-family evpn
      neighbor EVPN activate
   !
   address-family ipv4
      neighbor UNDERLAY activate
      network $2/32
!
end
EOF
}

spine spine1 10.0.0.1 65000 10.255.0.0 10.255.0.1 10.255.0.2 10.255.0.3 > configs/spine1.cfg
spine spine2 10.0.0.2 65000 10.255.0.4 10.255.0.5 10.255.0.6 10.255.0.7 > configs/spine2.cfg

# ------------------------------------------------------------------ leaves

leaf() { # name lo0 vtep asn ip_to_spine1 spine1_ip ip_to_spine2 spine2_ip eth11_vlan
cat <<EOF
hostname $1
username admin privilege 15 role network-admin secret admin
!
service routing protocols model multi-agent
!
management api http-commands
   no shutdown
!
vlan 10
   name web
!
vlan 20
   name app
!
vrf instance blue
!
ip routing
ip routing vrf blue
!
ip virtual-router mac-address 00:1c:73:00:00:99
!
interface Loopback0
   ip address $2/32
!
interface Loopback1
   description VTEP
   ip address $3/32
!
interface Ethernet1
   no switchport
   mtu 9000
   ip address $5/31
!
interface Ethernet2
   no switchport
   mtu 9000
   ip address $7/31
!
interface Ethernet10
   description h1
   channel-group 10 mode active
!
interface Ethernet11
   switchport access vlan $9
!
interface Port-Channel10
   description h1
   switchport access vlan 10
   !
   evpn ethernet-segment
      identifier 0000:0000:0000:0000:0010
      route-target import 00:00:00:00:00:10
   lacp system-id 0000.0000.0010
!
interface Vlan10
   vrf blue
   ip address virtual 192.168.10.1/24
!
interface Vlan20
   vrf blue
   ip address virtual 192.168.20.1/24
!
interface Vxlan1
   vxlan source-interface Loopback1
   vxlan udp-port 4789
   vxlan vlan 10 vni 10010
   vxlan vlan 20 vni 10020
   vxlan vrf blue vni 50001
!
router bgp $4
   router-id $2
   no bgp default ipv4-unicast
   maximum-paths 4
   neighbor UNDERLAY peer group
   neighbor UNDERLAY remote-as 65000
   neighbor UNDERLAY send-community
   neighbor EVPN peer group
   neighbor EVPN remote-as 65000
   neighbor EVPN update-source Loopback0
   neighbor EVPN ebgp-multihop 3
   neighbor EVPN send-community extended
   neighbor 10.0.0.1 peer group EVPN
   neighbor 10.0.0.2 peer group EVPN
   neighbor $6 peer group UNDERLAY
   neighbor $8 peer group UNDERLAY
   !
   vlan 10
      rd $2:10010
      route-target both 10010:10010
      redistribute learned
   !
   vlan 20
      rd $2:10020
      route-target both 10020:10020
      redistribute learned
   !
   address-family evpn
      neighbor EVPN activate
   !
   address-family ipv4
      neighbor UNDERLAY activate
      network $2/32
      network $3/32
   !
   vrf blue
      rd $2:50001
      route-target import evpn 50001:50001
      route-target export evpn 50001:50001
      redistribute connected
!
end
EOF
}

leaf leaf1 10.0.0.3 10.0.1.3 65101 10.255.0.1 10.255.0.0 10.255.0.5 10.255.0.4 20 > configs/leaf1.cfg
leaf leaf2 10.0.0.4 10.0.1.4 65102 10.255.0.3 10.255.0.2 10.255.0.7 10.255.0.6 10 > configs/leaf2.cfg

echo "Lab files written to $LAB_DIR (cEOS image: $CEOS_IMAGE)"
