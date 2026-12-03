# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
# shellcheck shell=bash
# Common helpers for the scripts/board tools. Source it, do not execute it.
#
# Provides: configuration loading (board.env < board.env.local < environment),
# messages, POSIX quoting for the remote shell, dry-run execution and the ssh/
# scp option arrays shared by board_run / board_push / board_pull.

BOARD_TOOLS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export BOARD_TOOLS_DIR

BOARD_CONFIG_VARS=(BOARD_HOST BOARD_USER BOARD_SSH_PORT BOARD_SSH_KEY BOARD_REMOTE_DIR BOARD_KNOWN_HOSTS
  BOARD_UART BOARD_UART_SERIAL BOARD_UART_BAUD BOARD_NET_IF BOARD_NET_CON BOARD_MAC BOARD_HOSTNAME
  BOARD_PART XILINX_VITIS BOARD_HW_SERVER BOARD_JTAG_SERIAL BOARD_LOG_DIR)

board_prog() { basename "$0"; }
board_die() { echo "$(board_prog): $*" >&2; exit "${BOARD_DIE_STATUS:-1}"; }
board_warn() { echo "$(board_prog): warning: $*" >&2; }
board_info() { echo "$(board_prog): $*" >&2; }

board_load_config() {
  local v kv
  local saved=()
  for v in "${BOARD_CONFIG_VARS[@]}"; do
    if [ -n "${!v+x}" ]; then saved+=("$v=${!v}"); fi
  done
  # shellcheck source=../board.env
  . "$BOARD_TOOLS_DIR/board.env"
  if [ -f "$BOARD_TOOLS_DIR/board.env.local" ]; then
    # shellcheck disable=SC1091
    . "$BOARD_TOOLS_DIR/board.env.local"
  fi
  for kv in "${saved[@]}"; do
    export "${kv?}"
  done
  for v in "${BOARD_CONFIG_VARS[@]}"; do
    export "${v?}"
  done
}

# Quotes one word for a POSIX shell (the board runs bash/busybox).
board_q() {
  local s="$1" q="'" r="'\\''"
  printf "'%s'" "${s//$q/$r}"
}

# Quotes every argument and joins them with spaces.
board_join_q() {
  local out="" a
  for a in "$@"; do out+="$(board_q "$a") "; done
  printf '%s' "${out% }"
}

# Like board_join_q, but leaves words that need no quoting alone (for humans).
board_join_pretty() {
  local out="" a
  for a in "$@"; do
    if [[ "$a" =~ ^[A-Za-z0-9_./:=@,+%-]+$ ]]; then out+="$a "; else out+="$(board_q "$a") "; fi
  done
  printf '%s' "${out% }"
}

# Executes "$@", or prints it when BOARD_DRY_RUN=1.
board_exec() {
  if [ "${BOARD_DRY_RUN:-0}" = "1" ]; then
    echo "[dry-run] $(board_join_pretty "$@")"
    return 0
  fi
  "$@"
}

board_require_host() {
  [ -n "${BOARD_HOST:-}" ] || board_die "BOARD_HOST is not set: run 'board_discover --write' or set it in scripts/board/board.env.local"
}

# Fills BOARD_SSH_OPTS (common to ssh and scp; the port flag differs).
board_ssh_opts() {
  mkdir -p "$(dirname "$BOARD_KNOWN_HOSTS")"
  BOARD_SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new
    -o "UserKnownHostsFile=$BOARD_KNOWN_HOSTS" -o ServerAliveInterval=5 -o ServerAliveCountMax=6
    -o LogLevel=ERROR)
  if [ -n "${BOARD_SSH_KEY:-}" ] && [ -f "$BOARD_SSH_KEY" ]; then
    BOARD_SSH_OPTS+=(-i "$BOARD_SSH_KEY" -o IdentitiesOnly=yes)
  fi
}

# OpenSSH >= 9 uses SFTP for scp by default; dropbear has no sftp-server, so
# force the legacy protocol where the flag exists.
# shellcheck disable=SC2034  # BOARD_SCP_LEGACY is read by the callers
board_scp_legacy() {
  local out
  out="$(scp -O 2>&1 || true)"
  case "$out" in
    *"unknown option"* | *"illegal option"* | *"invalid option"*) BOARD_SCP_LEGACY=() ;;
    *) BOARD_SCP_LEGACY=(-O) ;;
  esac
}

# Remote paths: relative ones are taken under BOARD_REMOTE_DIR.
board_remote_path() {
  case "$1" in
    /*) printf '%s' "$1" ;;
    *) printf '%s/%s' "$BOARD_REMOTE_DIR" "$1" ;;
  esac
}

board_vitis_bin() {
  printf '%s/bin/%s' "$XILINX_VITIS" "$1"
}
