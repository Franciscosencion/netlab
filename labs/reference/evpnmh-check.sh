#!/usr/bin/env bash
# Checks for the evpnmh lab, including a failover test.  Usage: bash evpnmh-check.sh [c9s|docker]
set -uo pipefail
RUNTIME="${1:-c9s}"
cd "${LAB_DIR:-$HOME/labs/evpnmh}"
T=evpnmh.clab.yml

run() { # node command
  if [ "$RUNTIME" = "c9s" ]; then
    sudo CLAB_KUBECONFIG="$HOME/.kube/config" containerlab --runtime c9s exec -t "$T" \
      --label clab-node-name="$1" --cmd "$2" 2>&1 | grep -v ' INFO Parsing'
  else
    docker exec "clab-evpnmh-$1" sh -c "$2"
  fi
}
eos() { run "$1" "Cli -c \"$2\""; }
hdr() { printf '\n===== %s =====\n' "$*"; }

hdr "1. Host bond: both links in one LACP aggregator"
run h1 "cat /proc/net/bonding/bond0"

hdr "2. LACP on each leaf (Et10 bundled in Po10)"
eos leaf1 "show port-channel 10 detailed"
eos leaf2 "show port-channel 10 detailed"

hdr "3. Ethernet segment and DF election"
eos leaf1 "show bgp evpn instance"
eos leaf1 "show bgp evpn route-type ethernet-segment"
eos leaf1 "show bgp evpn route-type auto-discovery"

hdr "4. Warm up ARP"
run h1 "ping -c1 -W1 192.168.10.1" >/dev/null
run h2 "ping -c1 -W1 192.168.10.1" >/dev/null
run h3 "ping -c1 -W1 192.168.20.1" >/dev/null
sleep 3

hdr "5. h1 MAC learned on the ESI from both leaves"
eos leaf2 "show bgp evpn route-type mac-ip 192.168.10.11"
eos leaf2 "show mac address-table dynamic vlan 10"

hdr "6. Traffic, both links up"
run h1 "ping -c3 192.168.10.12"
run h1 "ping -c3 192.168.20.13"

hdr "7. Failover: take h1's link to leaf1 down"
run h1 "ip link set eth1 down"
sleep 5
run h1 "grep -A2 'Slave Interface' /proc/net/bonding/bond0"
run h1 "ping -c3 192.168.10.12"
run h1 "ping -c3 192.168.20.13"

hdr "8. Restore the link"
run h1 "ip link set eth1 up"
sleep 5
run h1 "grep -A2 'Slave Interface' /proc/net/bonding/bond0"
run h1 "ping -c3 192.168.20.13"
