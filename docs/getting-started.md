<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2025-2026 Rocco Martino -->
# Getting started: the accelerator on a Zybo Z7-20

This page takes you from the files of a release to the accelerator running under Linux on a
Digilent Zybo Z7-20, without Vivado and without building anything. Everything comes from the
[Releases](https://github.com/RoMartino/AXI-HDC-Accelerator/releases) page of the repository:

| Release file | Content |
|---|---|
| `hdc-accel-<version>-zybo-z7-20-sd-card.zip` | Files for a bootable microSD: `boot/BOOT.BIN` (FSBL, U-Boot and the v2 bitstream, SIMD 16), `boot/image.ub` (Linux kernel and device tree), `boot/boot.scr`, `rootfs.tar.gz` (PetaLinux 2022.1 root file system), `sd_card_prepare.sh`, `fclk0-100mhz.sh` |
| `hdc-accel-<version>-zybo-z7-20-bitstreams.zip` | For SIMD 4, 8 and 16: bitstream, hardware export (XSA), `ps7_init.tcl`, `BOOT.BIN`, build configuration and timing/resource summary |
| `hdc-accel-<version>-sw-armhf.tar.gz` | The programs `hdc-selftest`, `hdc-train`, `hdc-predict`, `hdc-bench`, `hdc-info`, the example `hdc-example-quickstart`, the Python tutorial and the Iris data, built for the board |
| `Source code` | The sources needed to use and rebuild the accelerator (RTL, IP packaging, FPGA flow, C++ library, reference model, documentation), without the testbenches |

Every archive has a `SHA256SUMS` file.

## 1. Prepare the microSD card (on a Linux PC)

You need a microSD card of at least 1 GB. The card gets two partitions: FAT32 with the boot
files, ext4 with the root file system (the kernel mounts it as `root=/dev/mmcblk0p2`).

```sh
unzip hdc-accel-<version>-zybo-z7-20-sd-card.zip && cd hdc-accel-<version>-zybo-z7-20-sd-card
sha256sum -c SHA256SUMS
lsblk -o NAME,SIZE,MODEL,TRAN,RM          # find the card reader, e.g. /dev/sdb
sudo ./sd_card_prepare.sh --device /dev/sdX --images boot --rootfs rootfs.tar.gz          # dry run
sudo ./sd_card_prepare.sh --device /dev/sdX --images boot --rootfs rootfs.tar.gz --yes    # ERASES the card
```

`sd_card_prepare.sh` only prints its commands unless you pass `--yes`, and refuses system disks,
mounted cards and devices larger than 128 GiB. By hand, the same is: a FAT32 partition (512 MiB)
with `BOOT.BIN`, `boot.scr` and `image.ub` copied in, and an ext4 partition with
`rootfs.tar.gz` extracted as root (`tar -xzpf`).

## 2. Boot the board

1. Insert the card, set jumper **JP5** to **SD**, connect the micro-USB port **PROG/UART** to
   the PC (it also powers the board, or use an external supply).
2. Open the serial console: `/dev/ttyUSB1` (the second interface of the on-board FTDI chip),
   115200 baud, 8N1, e.g. `picocom -b 115200 /dev/ttyUSB1`.
3. Log in as `petalinux`: the image asks you to choose its password at the first login. The
   programs need `/dev/mem`, so run them with `sudo`.

The first-stage boot loader in `BOOT.BIN` starts the programmable logic at **50 MHz**. The
accelerator works at that clock; to run it at the 100 MHz it was built and tested for, run once
after every boot:

```sh
sudo sh fclk0-100mhz.sh          # FPGA0_CLK_CTRL = 0x00100A00: IO PLL 1000 MHz / 10 / 1
```

## 3. Check the accelerator

Copy the programs to the board (with `scp` over Ethernet, or on a USB stick) into `/tmp`, which
is in RAM (the root file system is small):

```sh
tar -xzf hdc-accel-<version>-sw-armhf.tar.gz -C /tmp && cd /tmp/hdc-accel-<version>-sw-armhf
sudo ./bin/hdc-info --hw                      # identity: HDC accelerator 2.0.0: SIMD=16 ...
sudo ./bin/hdc-selftest --hw                  # every operation against the software model
```

`hdc-selftest` must end with `PASS` (exit code 0): it runs the six operations against the
reference model, the exception codes, the data transfers, the allowed aliases, the recovery of
the data path and the performance counters. On the reference board it takes about 6 seconds.

## 4. Classify a dataset

```sh
sudo ./bin/hdc-train --hw --train iris/train.csv --model iris.hdcm --seed 20261203
sudo ./bin/hdc-predict --hw --model iris.hdcm --test iris/test.csv
```

Expected: `accuracy 90.0 % (27/30)`, the same as the software model (`--backend ref`, or
`--compare-backends` to check every sample). The datasets use the CSV format of
`datasets/prepare.py` in the sources (features normalised to [0, 1], labels from 0); see
`datasets/README.md` to prepare others.

To learn the accelerator instruction by instruction there is a commented Python tutorial (in
Italian) that needs only the standard library: `sudo python3 hdc_tutorial.py`.

## 5. Use it in your own software or hardware

* **C++:** the library in `sw/` of the sources (`docs/software.md`): `hdc::Accelerator` for the
  instructions, `hdc::Classifier` with `AccelBackend` for a complete classifier;
  `examples/quickstart.cpp` is a short tour. Cross-compile with the toolchain file of Vitis
  2022.1 (`docs/software.md`, *Build*).
* **Registers:** `docs/register-map.md` describes every register and the instruction protocol,
  for a driver of your own.
* **Another bitstream:** the `bitstreams` archive has SIMD 4, 8 and 16; copy the `BOOT.BIN` of
  the configuration you want onto the FAT32 partition (the programs read the configuration from
  the hardware).
* **Your own Vivado design:** package the IP from `rtl/` with `ip/package_ip.tcl` and rebuild the
  reference design with `fpga/zybo-z7-20/` (`docs/hardware-build.md`, Vivado 2022.1).

## Notes

* The DMA buffers live in the memory region `0x30000000-0x37ffffff` that the device tree of
  `image.ub` reserves (`no-map`); the library refuses buffers in memory the kernel owns.
* The pre-built Linux images contain GPL software (Linux, U-Boot, BusyBox and the rest of the
  PetaLinux 2022.1 root file system, from AMD/Xilinx PetaLinux); see `NOTICE`.
* The first version of the accelerator (v1) is deprecated; its sources are at the tag `v1.0.0`.
  `docs/migrating-from-v1.md` lists what changed.
