#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
# FOR THE USER TO RUN (changes host network configuration).
# Creates a NetworkManager "shared" connection on the Ethernet port wired to
# the board: the host becomes 10.42.0.1/24, runs a DHCP server (NM's own
# dnsmasq) and NATs the board to the host's other connections.
set -euo pipefail
# shellcheck source=lib/common.sh
. "$(dirname "$(readlink -f "$0")")/lib/common.sh"

usage() {
  cat <<'EOF'
usage: host_net_shared.sh [--apply | --remove | --status] [--iface IF] [--name NAME]

Without options: prints the commands (nothing is changed).
  --apply   create (if missing) and activate the shared connection
  --remove  delete the connection
  --status  show the connection, the interface address and DHCP leases

Defaults: --iface BOARD_NET_IF (set it in board.env.local: the PC Ethernet
port wired to the board), --name BOARD_NET_CON (zybo-lab).
nmcli normally needs no sudo for the user of the desktop session (polkit);
if it answers "Not authorized", prefix the commands with sudo.

Why autoconnect-priority: an existing Ethernet profile without an interface
binding (see `nmcli -f NAME,TYPE,DEVICE connection show`) could otherwise be
activated on that port when the cable is plugged in; the higher priority
makes NetworkManager pick zybo-lab.
EOF
}

board_load_config
action=print iface="$BOARD_NET_IF" name="$BOARD_NET_CON"
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) action=apply; shift ;;
    --remove) action=remove; shift ;;
    --status) action=status; shift ;;
    --iface) iface="${2:?}"; shift 2 ;;
    --name) name="${2:?}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "host_net_shared.sh: unknown argument '$1'" >&2; usage >&2; exit 2 ;;
  esac
done

[ -n "$iface" ] || board_die "no interface: set BOARD_NET_IF in scripts/board/board.env.local or pass --iface"
add=(nmcli connection add type ethernet ifname "$iface" con-name "$name" ipv4.method shared
  ipv6.method ignore connection.autoconnect yes connection.autoconnect-priority 100)
up=(nmcli connection up "$name")

case "$action" in
  print)
    echo "# one-time setup (run as your desktop user; add sudo if nmcli says 'Not authorized'):"
    board_join_pretty "${add[@]}"; echo
    board_join_pretty "${up[@]}"; echo
    echo "# then plug the cable, power the board, and run: scripts/board/board_discover --scan --write"
    ;;
  apply)
    if nmcli -t -f NAME connection show | grep -qx "$name"; then
      echo "connection '$name' exists"
    else
      "${add[@]}"
    fi
    "${up[@]}" || echo "activation failed: cable plugged in? (the port must have carrier)" >&2
    ;;
  remove)
    nmcli connection delete "$name"
    ;;
  status)
    nmcli -f connection.id,connection.interface-name,ipv4.method,connection.autoconnect-priority connection show "$name" || true
    ip -4 addr show dev "$iface" || true
    f="/var/lib/NetworkManager/dnsmasq-$iface.leases"
    if [ -r "$f" ]; then echo "leases ($f):"; cat "$f"; fi
    ;;
esac
