#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
# Host side: build the V1 diagnostics, push them to the board, run them all
# (as root through sudo -n) and pull the results into results/<timestamp>/.
set -euo pipefail

here="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
repo="$(cd "$here/../../.." && pwd)"
tools="${BOARD_TOOLS:-$repo/scripts/board}"

usage() {
  cat <<'EOF'
usage: collect.sh [options]

  1. build: make cross (Vitis 2022.1 toolchain)      [--build-on-board: make native there]
  2. push sources + binaries to BOARD_REMOTE_DIR/v1_diagnostics (scp, one tarball)
  3. run:  sudo -n ./run_all.sh --out BOARD_REMOTE_DIR/results/<UTC timestamp>
  4. pull: results/<timestamp>/ next to this script (results.jsonl, summary.txt,
           meta.txt, logs/), plus host.txt with the git revision used

options:
  --build-on-board   compile on the board (g++ 11.2) instead of cross-compiling
  --no-build         reuse the existing build/cross/bin
  --only "a_clock h_baseline ..."   subset of diagnostics
  --diag-args "ARGS" extra arguments for every diagnostic
  --timeout-s N      per-diagnostic watchdog on the board (default 180)
  -n, --dry-run      print the board commands instead of running them
  -h, --help         this help

Needs: BOARD_HOST reachable with the ssh key (scripts/board/board_ssh_setup
--check) and passwordless sudo for petalinux (docs/board-lab.md).
Exit status: that of run_all.sh (0 all verdicts produced, 1 some missing).
EOF
}

build=cross only="" diag_args="" timeout_s=180 dry=0
while [ $# -gt 0 ]; do
  case "$1" in
    --build-on-board) build=board; shift ;;
    --no-build) build=none; shift ;;
    --only) only="${2:?}"; shift 2 ;;
    --diag-args) diag_args="${2-}"; shift 2 ;;
    --timeout-s) timeout_s="${2:?}"; shift 2 ;;
    -n|--dry-run) dry=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "collect.sh: unknown argument '$1'" >&2; usage >&2; exit 2 ;;
  esac
done

# shellcheck source=../../../scripts/board/lib/common.sh
. "$tools/lib/common.sh"
board_load_config
if [ "$dry" -eq 1 ]; then
  export BOARD_DRY_RUN=1
  [ -n "$BOARD_HOST" ] || export BOARD_HOST="<BOARD_HOST>"
fi
board_require_host

version="$(git -C "$repo" describe --always --dirty 2>/dev/null || echo unknown)"
ts="$(date -u +%Y%m%dT%H%M%SZ)"
remote_root="$BOARD_REMOTE_DIR"
remote_dir="$remote_root/v1_diagnostics"
remote_out="$remote_root/results/$ts"
bin_rel="build/cross/bin"

cd "$here"
case "$build" in
  cross) echo "== cross build ($version)"; make -s cross VERSION="$version" ;;
  board) bin_rel="build/native/bin" ;;
  none) [ -x build/cross/bin/h_baseline ] || board_die "no build/cross/bin: run without --no-build" ;;
esac

stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
items=(Makefile run_all.sh src)
[ "$build" = board ] || items+=("build/cross/bin")
tar czf "$stage/v1diag.tgz" "${items[@]}"
echo "== push ($(du -h "$stage/v1diag.tgz" | cut -f1)) to $BOARD_HOST:$remote_dir"
"$tools/board_push" "$stage/v1diag.tgz" "$remote_root"
# Results of manual runs (run_all.sh defaults to v1_diagnostics/results/) are
# moved to BOARD_REMOTE_DIR/results/ before the old tree is replaced.
# shellcheck disable=SC2016  # expanded by the board's shell, not here
unpack='set -e
rm -rf v1_diagnostics.new
mkdir v1_diagnostics.new
tar xzf v1diag.tgz -C v1_diagnostics.new
rm -f v1diag.tgz
if [ -d v1_diagnostics/results ]; then
  mkdir -p results
  for d in v1_diagnostics/results/*; do
    [ -e "$d" ] || continue
    b="$(basename "$d")"
    if [ -e "results/$b" ]; then mv "$d" "results/$b.kept-$$"; else mv "$d" results/; fi
    echo "kept earlier results: results/$b"
  done
fi
rm -rf v1_diagnostics
mv v1_diagnostics.new v1_diagnostics'
"$tools/board_run" --raw "cd $(board_q "$remote_root") && $unpack"

if [ "$build" = board ]; then
  echo "== native build on the board"
  "$tools/board_run" --raw "cd $(board_q "$remote_dir") && make -s native VERSION=$(board_q "$version")"
fi

echo "== run_all.sh on the board (results: $remote_out)"
run_args=(--bin-dir "$bin_rel" --out "$remote_out" --timeout-s "$timeout_s")
[ -z "$only" ] || run_args+=(--only "$only")
[ -z "$diag_args" ] || run_args+=(--diag-args "$diag_args")
rc=0
"$tools/board_run" --sudo --raw "cd $(board_q "$remote_dir") && ./run_all.sh $(board_join_q "${run_args[@]}")" || rc=$?
if [ "$rc" -gt 1 ]; then
  board_warn "run_all.sh exited with $rc (environment problem: see its message above)"
fi

echo "== pull results"
mkdir -p "$here/results"
"$tools/board_pull" -r "$remote_out" "$here/results"
if [ "$dry" -eq 0 ]; then
  {
    echo "collected_utc: $ts"
    echo "repo_revision: $version"
    echo "board: $BOARD_USER@$BOARD_HOST:$remote_dir"
    echo "build: $build ($bin_rel)"
    echo "run_all_exit: $rc"
  } > "$here/results/$ts/host.txt"
  echo
  cat "$here/results/$ts/summary.txt"
  echo "results: $here/results/$ts"
fi
exit "$rc"
