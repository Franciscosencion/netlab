#!/usr/bin/env bash
# Checks for a lab deployed from the netlab UI (default dc1: 2 spines, 6 leaves, 3 dual-homed hosts).
# Usage: bash scripts/lab-check.sh [lab-name]
set -uo pipefail
LAB="${1:-dc1}"
T="$HOME/.netlab/labs/$LAB/build/$LAB.clab.yml"
run() { sudo CLAB_KUBECONFIG="$HOME/.kube/config" containerlab --runtime c9s exec -t "$T" \
          --label clab-node-name="$1" --cmd "$2" 2>&1 | grep -v ' INFO Parsing'; }
eos() { run "$1" "Cli -c \"$2\""; }
hdr() { printf '\n===== %s =====\n' "$*"; }

hdr "1. Spine sessions: 6 underlay + 6 EVPN, all Established"
eos spine1 "show bgp summary"

hdr "2. Each leaf pair shares one Ethernet Segment"
for l in leaf1 leaf3 leaf5; do eos $l "show bgp evpn instance | include ESI|Interface|Designated|Non-Designated"; done

hdr "3. Host bonds: 2 ports in one aggregator"
for h in h1 h2 h3; do echo "-- $h"; run $h "grep -E 'Number of ports|Partner Mac' /proc/net/bonding/bond0"; done

hdr "4. Traffic"
run h1 "ping -c1 -W1 192.168.10.1" >/dev/null; run h2 "ping -c1 -W1 192.168.20.1" >/dev/null; run h3 "ping -c1 -W1 192.168.20.1" >/dev/null
sleep 2
echo "-- h2 -> h3: same VLAN 20 in green, different leaf pairs (expect replies, ttl 64)"
run h2 "ping -c3 192.168.20.12"
echo "-- h1 -> its gateway in blue (expect replies)"
run h1 "ping -c3 192.168.10.1"
echo "-- h1 -> h2: blue to green, separate VRFs (expect NO replies)"
run h1 "ping -c2 -W1 192.168.20.11"

hdr "5. Failover: h2 loses its link to leaf3"
run h2 "ip link set eth1 down"; sleep 5
run h2 "ping -c3 192.168.20.12"
run h2 "ip link set eth1 up"
