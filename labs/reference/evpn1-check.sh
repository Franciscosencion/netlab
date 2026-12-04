#!/usr/bin/env bash
# Checks for the evpn1 lab.  Usage: bash evpn1-check.sh [docker|c9s]
set -uo pipefail
RUNTIME="${1:-c9s}"
cd "${LAB_DIR:-$HOME/labs/evpn1}"
T=evpn1.clab.yml

run() { # node command
  if [ "$RUNTIME" = "c9s" ]; then
    sudo CLAB_KUBECONFIG="$HOME/.kube/config" containerlab --runtime c9s exec -t "$T" \
      --label clab-node-name="$1" --cmd "$2" 2>&1 | grep -v ' INFO Parsing'
  else
    docker exec "clab-evpn1-$1" sh -c "$2"
  fi
}
eos() { run "$1" "Cli -c \"$2\""; }
hdr() { printf '\n===== %s =====\n' "$*"; }

hdr "1. Underlay + EVPN sessions (spine1, leaf1)"
eos spine1 "show bgp summary"
eos leaf1 "show bgp evpn summary"

hdr "2. VTEPs seen by leaf1 (expect 10.0.1.4)"
eos leaf1 "show vxlan vtep"
eos leaf1 "show interfaces vxlan1 | include Source|Remote|VLAN"

hdr "3. Warm up host ARP/MAC learning"
run h1 "ping -c1 -W1 192.168.10.1" >/dev/null
run h2 "ping -c1 -W1 192.168.10.1" >/dev/null
run h3 "ping -c1 -W1 192.168.20.1" >/dev/null
run h4 "ping -c1 -W1 192.168.20.1" >/dev/null
sleep 3

hdr "4. EVPN routes on leaf1"
eos leaf1 "show bgp evpn route-type mac-ip"
eos leaf1 "show bgp evpn route-type imet"

hdr "5. MAC table (remote MACs point at Vx1)"
eos leaf1 "show mac address-table dynamic"

hdr "6. Tenant VRF routing table on leaf1"
eos leaf1 "show ip route vrf blue"

hdr "7. Traffic"
echo "-- h1 -> h2  same VLAN, other leaf (bridged over VXLAN, expect ttl 64)"
run h1 "ping -c3 192.168.10.12"
echo "-- h1 -> h3  other VLAN, same leaf (routed locally)"
run h1 "ping -c3 192.168.20.13"
echo "-- h1 -> h4  other VLAN, other leaf (symmetric IRB over L3VNI)"
run h1 "ping -c3 192.168.20.14"
echo "-- h1 -> h2  1400-byte packets (VXLAN inside the lab's own links)"
run h1 "ping -c3 -M do -s 1400 192.168.10.12"
