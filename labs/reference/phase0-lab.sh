#!/usr/bin/env bash
# Phase 0 lab: 2 spines + 2 leaves (cEOS) + 2 Linux hosts, eBGP underlay, routed host ports.
# Creates ~/labs/phase0 with the containerlab topology and cEOS startup configs.
set -euo pipefail

CEOS_IMAGE="${CEOS_IMAGE:-ceos:4.36.3.2M}"
LAB_DIR="$HOME/labs/phase0"
mkdir -p "$LAB_DIR/configs"
cd "$LAB_DIR"

cat > phase0.clab.yml <<EOF
name: phase0
topology:
  kinds:
    arista_ceos:
      image: ${CEOS_IMAGE}
  nodes:
    spine1: {kind: arista_ceos, startup-config: configs/spine1.cfg}
    spine2: {kind: arista_ceos, startup-config: configs/spine2.cfg}
    leaf1:  {kind: arista_ceos, startup-config: configs/leaf1.cfg}
    leaf2:  {kind: arista_ceos, startup-config: configs/leaf2.cfg}
    h1:
      kind: linux
      image: ghcr.io/hellt/network-multitool
      exec:
        - ip addr add 192.168.10.11/24 dev eth1
        - ip route add 192.168.0.0/16 via 192.168.10.1
        - ip route add 10.0.0.0/8 via 192.168.10.1
    h2:
      kind: linux
      image: ghcr.io/hellt/network-multitool
      exec:
        - ip addr add 192.168.20.12/24 dev eth1
        - ip route add 192.168.0.0/16 via 192.168.20.1
        - ip route add 10.0.0.0/8 via 192.168.20.1
  links:
    - endpoints: ["spine1:eth1", "leaf1:eth1"]
    - endpoints: ["spine1:eth2", "leaf2:eth1"]
    - endpoints: ["spine2:eth1", "leaf1:eth2"]
    - endpoints: ["spine2:eth2", "leaf2:eth2"]
    - endpoints: ["leaf1:eth10", "h1:eth1"]
    - endpoints: ["leaf2:eth10", "h2:eth1"]
EOF

# Common header for every cEOS node. Management IP is set by containerlab at boot.
header() {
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
EOF
}

routed_if() { # name ip/len
cat <<EOF
interface $1
   no switchport
   mtu 9000
   ip address $2
!
EOF
}

# Addressing
#   Loopbacks: spine1 10.0.0.1, spine2 10.0.0.2, leaf1 10.0.0.3, leaf2 10.0.0.4
#   P2P /31:   spine1-leaf1 10.255.0.0/31, spine1-leaf2 10.255.0.2/31,
#              spine2-leaf1 10.255.0.4/31, spine2-leaf2 10.255.0.6/31
#   Hosts:     h1 192.168.10.11/24 (gw .1 on leaf1), h2 192.168.20.12/24 (gw .1 on leaf2)
#   ASNs:      spines 65000, leaf1 65101, leaf2 65102

{
header spine1
cat <<EOF
interface Loopback0
   ip address 10.0.0.1/32
!
EOF
routed_if Ethernet1 10.255.0.0/31
routed_if Ethernet2 10.255.0.2/31
cat <<EOF
router bgp 65000
   router-id 10.0.0.1
   maximum-paths 4
   neighbor 10.255.0.1 remote-as 65101
   neighbor 10.255.0.3 remote-as 65102
   network 10.0.0.1/32
!
end
EOF
} > configs/spine1.cfg

{
header spine2
cat <<EOF
interface Loopback0
   ip address 10.0.0.2/32
!
EOF
routed_if Ethernet1 10.255.0.4/31
routed_if Ethernet2 10.255.0.6/31
cat <<EOF
router bgp 65000
   router-id 10.0.0.2
   maximum-paths 4
   neighbor 10.255.0.5 remote-as 65101
   neighbor 10.255.0.7 remote-as 65102
   network 10.0.0.2/32
!
end
EOF
} > configs/spine2.cfg

{
header leaf1
cat <<EOF
interface Loopback0
   ip address 10.0.0.3/32
!
EOF
routed_if Ethernet1 10.255.0.1/31
routed_if Ethernet2 10.255.0.5/31
cat <<EOF
interface Ethernet10
   no switchport
   ip address 192.168.10.1/24
!
router bgp 65101
   router-id 10.0.0.3
   maximum-paths 4
   neighbor 10.255.0.0 remote-as 65000
   neighbor 10.255.0.4 remote-as 65000
   network 10.0.0.3/32
   network 192.168.10.0/24
!
end
EOF
} > configs/leaf1.cfg

{
header leaf2
cat <<EOF
interface Loopback0
   ip address 10.0.0.4/32
!
EOF
routed_if Ethernet1 10.255.0.3/31
routed_if Ethernet2 10.255.0.7/31
cat <<EOF
interface Ethernet10
   no switchport
   ip address 192.168.20.1/24
!
router bgp 65102
   router-id 10.0.0.4
   maximum-paths 4
   neighbor 10.255.0.2 remote-as 65000
   neighbor 10.255.0.6 remote-as 65000
   network 10.0.0.4/32
   network 192.168.20.0/24
!
end
EOF
} > configs/leaf2.cfg

echo "Lab files written to $LAB_DIR"
echo "Next:  cd $LAB_DIR && sudo containerlab deploy -t phase0.clab.yml"
