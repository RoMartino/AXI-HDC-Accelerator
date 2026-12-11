<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2025-2026 Rocco Martino -->
# Board lab: Zybo Z7-20 attached to the development PC

How the Digilent Zybo Z7-20 (Zynq-7000 `xc7z020clg400-1`) is set up next to
the PC, how it boots the prebuilt PetaLinux 2022.1 image in `petalinux/`, how
the host talks to it, and how the hardware diagnostics are run. The tools live
in `scripts/board/` (reusable for v2). The V1 diagnostics of section 8
(`tests/board/v1_diagnostics/`) left the tree in v2.0.0 with the v1 accelerator; they are at the
tag `v1.0.0`. For the v2 accelerator under Linux use `hdc-selftest` (`docs/software.md`).

Everything that changes the host (network, SD card) is a script **you** run;
the other tools are safe by default (dry runs unless `--yes`).

## 1. The image on the card (V9)

| item | value |
|---|---|
| boot files (FAT32, partition 1) | `petalinux/boot/BOOT.BIN` (FSBL + V9 bitstream + U-Boot), `boot.scr`, `image.ub` (kernel 5.15.19-xilinx-v2022.1 + device tree) |
| root filesystem (ext4, partition 2) | `petalinux/rootfs/rootfs.tar.gz`; bootargs `console=ttyPS0,115200 root=/dev/mmcblk0p2 rw rootwait cma=256M` |
| hostname / MAC | `ZYNQ_HDC_HW_ACCL_V2`, `00:0a:35:00:1e:53` (PetaLinux default) |
| network | `eth0` by DHCP (`/etc/network/interfaces`), dropbear ssh on port 22 (root login disabled) |
| users | `petalinux` (password must be set at the first login, `sudo` asks for it), root locked |
| on the rootfs | gcc/g++ 11.2, make, python3.9 (no numpy), scp, fpgautil, busybox devmem; **no** rsync, sftp-server, coreutils `timeout` |
| PL (V9) | SIMD=16, COUNTER_BITS=16, ADDR_WIDTH=16, SPM_NUM=4, FCLK0 = 90.909 MHz (IO PLL 1000 MHz / 11) |
| address map | accelerator `0x40000000` (4 KiB), AXI DMA `0x40400000` (direct mode, 16-bit lengths), AXI GPIO `0x41200000` (1 bit: accelerator `rst_ni`), reserved DDR `0x30000000`-`0x37FFFFFF` (TX buffer `0x30000000`, RX `0x34000000`) |
| interrupts | IRQ_F2P = the two AXI DMA interrupts (owned by the kernel `xilinx_dma` driver); the accelerator's busy/done are not wired |

The authoritative description of the hardware is `design_1.hwh` inside
`petalinux/hw/ZYNQ_HDC_HW_ACCL_V9.xsa` (its bitstream is byte-identical to
the one in `BOOT.BIN`); `automation/BD_*.tcl` does **not** match V9 (FIFO
depth, interrupts).

## 2. Physical setup

* **Boot mode jumper JP5: SD.** (QSPI and JTAG are the other positions.)
* **Power jumper JP6: WALL** with the Zybo 5 V supply (center positive) —
  recommended, Linux plus the PL can exceed what a USB port provides — or
  **USB** to run from the PROG/UART cable alone.
* **micro-USB "PROG/UART"** to the PC: one FT2232 with two interfaces,
  interface 0 = JTAG (used by `hw_server`), interface 1 = UART
  (`/dev/serial/by-id/usb-Digilent_*-if01-port0`, usually `/dev/ttyUSB1`).
  When `hw_server` runs it detaches the kernel driver from interface 0 and
  `/dev/ttyUSB0` disappears: expected, the UART is unaffected.
* **Ethernet**: to a PC Ethernet port (option A) or to the LAN (option B).
* **microSD** in the slot under the board.
* Power switch: POWER. The DONE LED lights when the PL is configured (FSBL
  loads the V9 bitstream from `BOOT.BIN` before U-Boot).

Several Digilent boards share the same USB IDs and product string; with more
than one attached, use `scripts/board/board_jtag_program --list` to map JTAG
cable serial -> board -> UART, and set `BOARD_UART_SERIAL` in
`scripts/board/board.env.local`.

## 3. SD card preparation (destructive, with sudo)

```sh
lsblk -o NAME,SIZE,MODEL,TRAN,RM,MOUNTPOINT                    # find the card: /dev/sdX or /dev/mmcblkN
sudo scripts/board/sd_card_prepare.sh --device /dev/sdX         # dry run: checks + the exact command list
sudo scripts/board/sd_card_prepare.sh --device /dev/sdX --yes   # ERASES /dev/sdX after you type its name
```

The script refuses non-block devices, partitions, NVMe disks, any disk
underneath `/`, `/boot`, `/boot/efi`, `/home`, `/usr`, `/var` or an active swap
(full `lsblk -s` ancestry, so LVM and LUKS stacks are covered), a card with a
mounted partition (unmount it yourself; nothing is unmounted automatically),
disks above 128 GiB (`--max-gib`) and disks that are neither removable nor
USB/MMC (`--allow-fixed`). What it does,
should you prefer to type it yourself (**every command destroys data on the
device given**):

```sh
DEV=/dev/sdX                       # the card, NOT a partition; P1/P2 = ${DEV}1/${DEV}2 (mmcblk: ${DEV}p1/p2)
lsblk -o NAME,MOUNTPOINT $DEV      # nothing may be mounted (desktops auto-mount cards): udisksctl unmount -b <partition>
sudo wipefs -a $DEV
printf 'label: dos\nunit: sectors\n\nstart=2048, size=1048576, type=c, bootable\nstart=1050624, type=83\n' | sudo sfdisk --wipe always $DEV
sudo mkfs.vfat -F 32 -n BOOT ${DEV}1
sudo mkfs.ext4 -F -L rootfs ${DEV}2
sudo mkdir -p /mnt/zboot /mnt/zroot
sudo mount ${DEV}1 /mnt/zboot && sudo cp petalinux/boot/{BOOT.BIN,boot.scr,image.ub} /mnt/zboot/ && sudo umount /mnt/zboot
sudo mount ${DEV}2 /mnt/zroot && sudo tar -xzpf petalinux/rootfs/rootfs.tar.gz --numeric-owner -C /mnt/zroot && sudo umount /mnt/zroot
sync
```

## 4. First boot and first login

```sh
scripts/board/board_console          # built-in terminal, logs to scripts/board/logs/uart-YYYYMMDD.log, exit Ctrl-]
#   (or --minicom / --screen)
```

Power on. U-Boot loads `image.ub` from partition 1, the kernel mounts
partition 2. After ~20 s: `ZYNQ_HDC_HW_ACCL_V2 login:`. Log in as
`petalinux`; the password is expired by design, so the first login asks for a
new one (twice). This step is interactive on purpose: the tools never set
passwords.

Passwordless sudo (needed by `run_all.sh`, `fpgautil`, `devmem`; acceptable on
a lab board, not on anything exposed):

```sh
echo 'petalinux ALL=(ALL) NOPASSWD: ALL' | sudo tee /etc/sudoers.d/90-lab-nopasswd
sudo chmod 0440 /etc/sudoers.d/90-lab-nopasswd
sudo -n true && echo ok
```

Non-interactive UART access (works before the network does):

```sh
python3 scripts/board/board_uart.py ports                 # candidate ports
python3 scripts/board/board_uart.py listen --seconds 10   # passive capture
python3 scripts/board/board_uart.py state                 # listen only: login / shell / u-boot / booting / silent
python3 scripts/board/board_uart.py state --newline       # send one CR first (stops a U-Boot autoboot countdown!)
python3 scripts/board/board_uart.py run -- uname -a       # output + remote exit status (shell must be logged in)
python3 scripts/board/board_uart.py ip                    # IPv4 of eth0
```

`run` refuses to act at a login prompt and `login` refuses the forced password
change, so a script can never lock you out. Commands that need a prompt
(`run`, `ip`, `install-key`, `login`) listen first and send nothing while U-Boot
counts down to autoboot.

Logs (`scripts/board/logs/`) contain everything the board prints, including
its echo of what is typed in the console (passwords are not echoed by the
board); the non-interactive tools log what they send, except passwords, which
appear as `<redacted N bytes>`. Treat the logs as private.

## 5. Network

Configuration: `scripts/board/board.env` (committed defaults) <
`scripts/board/board.env.local` (per machine, gitignored) < environment.
Machine-specific values belong in `board.env.local`, e.g.:

```sh
BOARD_NET_IF="<the PC Ethernet port wired to the board>"   # ip -br link
XILINX_VITIS="/path/to/Xilinx/Vitis/2022.1"                 # if settings64.sh is not sourced
BOARD_UART_SERIAL="<FTDI serial>"                           # only with several Digilent boards attached
```

### Option A: direct cable to the PC (recommended)

NetworkManager "shared" mode: the PC takes `10.42.0.1/24` on `$BOARD_NET_IF`,
serves DHCP with its own dnsmasq and NATs the board to the PC's uplink.
One-time setup, run by you:

```sh
scripts/board/host_net_shared.sh            # prints the commands
scripts/board/host_net_shared.sh --apply    # = the two commands below
nmcli connection add type ethernet ifname "$BOARD_NET_IF" con-name zybo-lab ipv4.method shared \
      ipv6.method ignore connection.autoconnect yes connection.autoconnect-priority 100
nmcli connection up zybo-lab
```

Notes: the priority makes NetworkManager prefer `zybo-lab` over any existing
Ethernet profile without an interface binding (`nmcli -f NAME,TYPE,DEVICE
connection show`), which it might otherwise activate on the port. A system
`dnsmasq` service bound to all interfaces conflicts with the shared-mode
dnsmasq (check `systemctl status dnsmasq`). Undo with
`host_net_shared.sh --remove`.

### Option B: board on the LAN

Plug the board into the router: it gets an address from the router's DHCP.
Find it with `board_discover --scan --iface <the PC interface on that LAN>`
(one ping per address of its /24) or `board_discover --uart`.

### Discovery

```sh
scripts/board/board_discover [--scan] [--uart] [--write]
```

Looks in the neighbour table (MAC `00:0a:35:00:1e:53`, or the Xilinx OUI),
in the NetworkManager leases (`/var/lib/NetworkManager/dnsmasq-*.leases`) and,
with `--uart`, asks the board; confirms each candidate by its dropbear banner
on port 22. `--write` stores `BOARD_HOST` in `board.env.local`.

## 6. ssh

Dropbear 2020.81 reads `/home/petalinux/.ssh/authorized_keys` (`~/.ssh` 0700,
the file 0600, home not group/world writable).

```sh
scripts/board/board_ssh_setup --generate       # ~/.ssh/zybo_lab_ed25519 (dedicated, no passphrase)
scripts/board/board_ssh_setup --install-ssh    # ssh-copy-id, asks the password once
scripts/board/board_ssh_setup --install-uart   # alternative without network (console logged in)
scripts/board/board_ssh_setup --check          # key login + passwordless sudo
```

The host key of the board is kept in `scripts/board/.state/known_hosts`
(accept-new); re-flashing the card creates a new host key: delete that file.

Everyday helpers (all with `--help` and `-n/--dry-run`):

```sh
scripts/board/board_run uname -a                       # exit status propagated (255 = ssh failed)
scripts/board/board_run --raw 'dmesg | tail -n 20'      # one string, pipes allowed
scripts/board/board_run --sudo -- cat /sys/kernel/debug/clk/fclk0/clk_rate
scripts/board/board_push -r build/ v1                   # scp into /home/petalinux/lab/v1
scripts/board/board_pull -r results/x ./here            # scp back
```

scp is used because the rootfs has neither rsync nor an sftp server (the
helpers add `-O` automatically on OpenSSH >= 9).

## 7. Loading a bitstream (later, v2)

The V1 diagnostics need no programming: FSBL loads V9 at boot.

* Running board, via the FPGA manager:
  `scripts/board/board_fpga_load FILE.bit` validates the file (header part and
  the IDCODE inside the bitstream must be `xc7z020`), converts it to the
  byte-swapped `.bit.bin` the Zynq FPGA manager wants
  (`bootgen -image x.bif -arch zynq -process_bitstream bin -w on`, with
  `x.bif` = `all: { FILE.bit }`), and prints the plan; with `--yes` it copies
  it and runs `sudo -n fpgautil -b FILE.bit.bin -f Full [-o overlay.dtbo]`,
  then checks `fpga0/state` and optional `--check-reg 0x4000002C=16`.
* Recovery over JTAG: `scripts/board/board_jtag_program --list` (read-only)
  and `scripts/board/board_jtag_program [--serial S] --yes FILE.bit`
  (`xsct`: `fpga -file` on the single `xc7z020` target; refuses other devices
  and ambiguous chains). It starts `hw_server` if none is listening and stops
  it afterwards.

Either way, stop every process that uses the accelerator first: an AXI access
to the PL during reconfiguration hangs the interconnect, and only a power
cycle recovers. A v2 with a different address map needs a device-tree overlay
(`--dtbo`).

## 8. Running the V1 diagnostics

*History: `tests/board/v1_diagnostics/` is at the tag `v1.0.0` (removed from the tree in v2.0.0).*

```sh
tests/board/v1_diagnostics/collect.sh                    # cross-build, push, run as root, pull
tests/board/v1_diagnostics/collect.sh --only "a_clock h_baseline"
tests/board/v1_diagnostics/collect.sh --build-on-board   # compile with the board's g++ 11.2
```

`run_all.sh` requires `fpga0/state` to be exactly `operating` (`--force`
overrides) and root; `collect.sh` moves results of earlier manual runs
(`v1_diagnostics/results/`) to `BOARD_REMOTE_DIR/results/` before replacing
the remote tree.

Results: `tests/board/v1_diagnostics/results/<UTC>/` with `results.jsonl`
(one JSON line per diagnostic), `summary.txt`, `meta.txt` (kernel, FPGA
manager state, DMA driver binding), `logs/` and `host.txt` (git revision).
On the board directly: `cd ~/lab/v1_diagnostics && sudo ./run_all.sh`.

Host-side tests, no board needed:

```sh
make -C tests/board/v1_diagnostics test     # unit tests, every diagnostic on the behavioural model, run_all/collect self-tests
scripts/board/tests/run_tests.sh            # every scripts/board tool with stubs, fake console on a pty
```

## 9. Safety rules of the lab

* Diagnostics access, through `/dev/mem`, only: the accelerator registers,
  the AXI DMA, the AXI GPIO, the reserved DDR buffers, the SLCR clock
  registers read-only, and the L2C-310 Cache Sync register (write 0, poll;
  `--no-l2-sync` disables it). Every poll has a timeout and every program leaves the
  accelerator reset-released and idle (watchdog and signal handlers included).
* Nothing programs the FPGA, reboots the board, sets passwords or writes the
  SD card without an explicit `--yes` from a person.
* Host configuration (NetworkManager, SD card) is changed only by the two
  user-run scripts, `host_net_shared.sh` and `sd_card_prepare.sh`.

## 10. Bare-metal tests over JTAG (no SD card, no network)

`tests/board/jtag/` tests the accelerator with only the PROG/UART cable,
with JP5 on **JTAG**. Nothing is written to the SD card or the QSPI flash: the
bitstream goes into the PL configuration memory and a small program into the
on-chip memory (OCM), both volatile.

```sh
tests/board/jtag/hdcboard.py all                       # every suite, V9 configuration
tests/board/jtag/hdcboard.py all --config tests/board/jtag/configs/v2-simd4.json --seeds 1,2,3
tests/board/jtag/hdcboard.py info diag                  # a quick health check and the V9 diagnostics
tests/board/jtag/hdcboard.py regress --scale 0.1        # fewer random cases
tests/board/jtag/hdcboard.py info --set fclk0.divisor0=10        # FCLK0 = 1000/10 = 100 MHz
tests/board/jtag/hdcboard.py all --config tests/board/jtag/configs/<other>.json
```

How it works:

* `hdcjtag/board.py` drives `xsdb` through a pipe. Bring-up: `rst -system`,
  `fpga -file`, `ps7_init`, `ps7_post_config`, optional FCLK0 divisors (the PL
  is held in reset while the clock changes), then the executor ELF into OCM.
* `executor/` is a freestanding Cortex-A9 program (MMU and data cache off, so
  the DMA buffers need no cache maintenance). It runs a *program*: a list of
  register writes, reads, polls with timeout, delays and timestamps at
  physical addresses. It knows nothing about the accelerator, so it serves
  every bitstream.
* The host builds the programs in Python (`hdcjtag/accel_v1.py` for the v1
  register map), uploads data and program to DDR, starts core 0 and watches a
  mailbox in DDR (read through the debug port while the core runs). Results
  and DMA output are read back the same way.
* Every DMA wait and poll has a timeout inside the executor. If a batch does
  not finish (for example an AXI transaction that never gets an answer), the
  host times out, opens a new `xsdb` session and repeats the whole bring-up
  (`rst -system` and reprogramming). No power cycle is needed.
* Configuration (`configs/v9.json`): bitstream or XSA, `ps7_init.tcl`, FCLK0
  divisors and expected frequency, address map, register offsets, opcodes,
  generics, counter layout (`accel.layout`), driver module (`driver`), rules of
  use (`protocol`), the defects present on the build (`defects`) and the
  regression regions where those defects show (`risk_regions`). A
  configuration may `extend` another one (dictionaries merged key by key).
* v2 builds: `configs/v2.json` (SIMD 16), `v2-simd8.json`, `v2-simd4.json`
  (bitstreams of `make -C fpga/zybo-z7-20 all RTL=rtl SIMD=<n>`, expected in
  `build/fpga/rtl-simd<n>-cb16-aw16/`), driver `hdcjtag/accel_v2.py` with the
  protocol of `docs/register-map.md`: wait for `STATUS.busy` = 0, clear the
  flags (W1C `0x1E`), write the operands and INSTR, poll STATUS, read
  EXC_CODE/EXC_INFO before the next clear; no reset, no settle delay. The host
  checks every instruction against `hdcref.isa` (done, or the exact exception),
  `rejected` = 0 and the growth of its PERF_* counter against the cycle
  formulas. `defects` is empty: every v1 defect must give
  `bug-not-reproduced`. Suites only for v2: `contract` (register map, bus
  errors, flags, exceptions, soft reset, interrupt), `bsc` (the BSC rules),
  `stress` (random instruction streams against a scratchpad model, XADC
  temperature; `--set soak.minutes=M` for a long run); `all` runs every suite
  the driver supports.
* Expected verdicts: every result line carries a defect id or none. A line
  without one must pass; a line whose defect is listed in `defects` must be
  `bug-confirmed`; any other tagged line must be `bug-not-reproduced`. The run
  exits with 1 if any line differs, so the same suites that pass on V9 by
  confirming its defects fail on a build that declares none.
* Interrupts are observed by polling the GIC distributor (`hdcjtag/gic.py`,
  validated with the AXI DMA interrupts on V9).

Options: `--seeds A,B,C` (every suite once per seed), `--scale X`,
`--set key=value`, `--only test,...` (debugging only), `--out DIR` (must not
exist).

Offline: `python3 -m pytest tests/board/jtag/tests -q` runs the suites on
`tests/fakeboard.py` (an ideal accelerator, v1 map and v2) with fault
injection, without board or Vivado.

Results: `tests/board/jtag/results/<UTC>-<config>/` with `results.jsonl` (one
line per verdict, with `expected` and `as_expected`), `summary.txt`,
`meta.json` (git state including untracked files, SHA-256 of bitstream,
`ps7_init.tcl`, executor and configuration, clocks, seeds) and `xsdb.log`.

## 11. Troubleshooting

| symptom | likely cause | fix |
|---|---|---|
| no UART output | wrong port, board off, another Digilent board | `board_uart.py ports`, `board_jtag_program --list`, power switch / JP6 |
| `Zynq>` prompt | U-Boot did not find the boot script on SD | JP5 on SD, card seated, re-run `sd_card_prepare.sh` |
| reboots or hangs right after the kernel starts | weak USB power | 5 V supply, JP6 on WALL |
| no address on eth0 | cable, `zybo-lab` down | `host_net_shared.sh --status`, `nmcli connection up zybo-lab` |
| ssh host key changed | card re-flashed | `rm scripts/board/.state/known_hosts` |
| `sudo: a password is required` | NOPASSWD rule missing | section 4 |
| `/dev/ttyUSB0` vanished | `hw_server` took the JTAG interface | expected; the UART is interface 1 |
| board frozen during a PL access | AXI transaction never answered | power cycle |
| `no xc7z020 on the JTAG chain`, no `0403:6010` in `lsusb`, `error -71` in `dmesg` | the FT2232 of the board disconnected (board off, cable) | power switch / wall supply, re-plug the PROG/UART cable |
