# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Hardware build for the Digilent Zybo Z7-20 with Vivado 2022.1.
#
#   make -C fpga/zybo-z7-20 bitstream SIMD=16 RTL=hdl     # rebuild V9 from hdl/
#   make -C fpga/zybo-z7-20 all       SIMD=16 RTL=hdl     # + xsa, reports, checks, boot files
#
# Outputs in build/fpga/<CONFIG>/ (CONFIG = <RTL>-simd<SIMD>-cb<CB>-aw<AW>).
# See docs/hardware-build.md for prerequisites, targets and outputs.

SHELL       := /bin/bash
.SHELLFLAGS := -eo pipefail -c
.DELETE_ON_ERROR:
.SUFFIXES:

VIVADO_ROOT     ?= $(HOME)/Programmi/Xilinx/Vivado/2022.1
VIVADO_SETTINGS ?= $(VIVADO_ROOT)/settings64.sh
PYTHON          ?= python3

BOARD_DIR := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
REPO      := $(abspath $(BOARD_DIR)/../..)
BUILD     ?= $(REPO)/build

# ---- Configuration ----------------------------------------------------------
RTL     ?= hdl
SIMD    ?= 16
CB      ?= 16
AW      ?= 16
PROFILE ?= $(if $(filter hdl,$(RTL)),v9,v2)
CONFIG  ?= $(RTL)-simd$(SIMD)-cb$(CB)-aw$(AW)
THREADS ?= 4
# Vivado implementation strategy of impl_1 ("default": Vivado Implementation
# Defaults); post-route phys_opt_design is always enabled.
IMPL_STRATEGY ?= default

# Profile keys (configs/$(PROFILE).tcl) that may be overridden: KEY=VALUE.
OVERRIDABLE := SPM_NUM PERF DMA_LEN_WIDTH ACCEL_IRQ FIFO_DEPTH DMA_BURST FCLK0_MHZ IP_VLNV STREAM_RESET

OUT     := $(BUILD)/fpga/$(CONFIG)
IP_REPO := $(BUILD)/ip/$(RTL)
LOGS    := $(OUT)/logs
PROJECT := hdc_zybo
BIT     := $(OUT)/$(PROJECT).bit
XSA     := $(OUT)/$(PROJECT).xsa

# Reference V9 artefacts (moved to the release attachments in v2.0.0).
V9_XSA     ?= $(REPO)/petalinux/hw/ZYNQ_HDC_HW_ACCL_V9.xsa
V9_BOOTBIN ?= $(REPO)/petalinux/boot/BOOT.BIN

TCLARGS := PROFILE=$(PROFILE) RTL=$(RTL) SIMD=$(SIMD) CB=$(CB) AW=$(AW) \
           OUT=$(OUT) IP_REPO=$(IP_REPO) THREADS=$(THREADS) IMPL_STRATEGY=$(IMPL_STRATEGY) \
           $(foreach k,$(OVERRIDABLE),$(if $($(k)),$(k)=$($(k))))

RTL_SOURCES := $(shell find $(REPO)/$(RTL) -name '*.vhd' 2>/dev/null)
FLOW_FILES  := $(BOARD_DIR)/bd.tcl $(BOARD_DIR)/ps7_v9.tcl \
               $(wildcard $(BOARD_DIR)/configs/*.tcl) \
               $(wildcard $(BOARD_DIR)/constraints/*.xdc) \
               $(BOARD_DIR)/tcl/common.tcl $(BOARD_DIR)/tcl/project.tcl

# $(call vivado,<work dir>,<log file>,<script>,<tclargs>)
define vivado
	@mkdir -p $(1) $(dir $(2))
	source $(VIVADO_SETTINGS) >/dev/null && cd $(1) && \
	  vivado -mode batch -notrace -nojournal -log $(2) -source $(3) -tclargs $(4)
endef

.PHONY: help ip project synth impl bitstream xsa reports check check-ps7 \
        check-timing compare-v9 boot bitbin all ps7-tcl test clean

help:
	@echo "Targets: ip project synth impl bitstream xsa reports check boot all ps7-tcl test clean"
	@echo "Variables: RTL=$(RTL) SIMD=$(SIMD) CB=$(CB) AW=$(AW) PROFILE=$(PROFILE) THREADS=$(THREADS)"
	@echo "Output: $(OUT)"

all: bitstream xsa reports check boot

# ---- Build steps ------------------------------------------------------------
$(BUILD)/.gitignore:
	@mkdir -p $(BUILD) && printf '*\n' > $@

ip: $(IP_REPO)/component.xml
$(IP_REPO)/component.xml: $(RTL_SOURCES) $(REPO)/ip/package_ip.tcl | $(BUILD)/.gitignore
	$(call vivado,$(BUILD)/ip,$(BUILD)/ip/package_ip_$(RTL).log,$(REPO)/ip/package_ip.tcl,\
	  RTL=$(RTL) OUT=$(IP_REPO) $(if $(IP_VLNV),VLNV=$(IP_VLNV)))

# Re-create the project when the configuration arguments change.
$(OUT)/config.args: FORCE | $(BUILD)/.gitignore
	@mkdir -p $(OUT)
	@echo '$(TCLARGS)' | cmp -s - $@ || echo '$(TCLARGS)' > $@
.PHONY: FORCE
FORCE:

project: $(OUT)/.project.done
$(OUT)/.project.done: $(IP_REPO)/component.xml $(OUT)/config.args $(FLOW_FILES)
	@rm -f $(OUT)/.synth.done $(OUT)/.impl.done $(BIT) $(XSA)
	$(call vivado,$(OUT),$(LOGS)/project.log,$(BOARD_DIR)/tcl/project.tcl,$(TCLARGS))
	@touch $@

synth: $(OUT)/.synth.done
$(OUT)/.synth.done: $(OUT)/.project.done
	$(call vivado,$(OUT),$(LOGS)/synth.log,$(BOARD_DIR)/tcl/run.tcl,STEP=synth $(TCLARGS))
	@touch $@

impl: $(OUT)/.impl.done
$(OUT)/.impl.done: $(OUT)/.synth.done
	$(call vivado,$(OUT),$(LOGS)/impl.log,$(BOARD_DIR)/tcl/run.tcl,STEP=impl $(TCLARGS))
	@touch $@

bitstream: $(BIT)
$(BIT): $(OUT)/.impl.done
	$(call vivado,$(OUT),$(LOGS)/bitstream.log,$(BOARD_DIR)/tcl/run.tcl,STEP=bitstream $(TCLARGS))

xsa: $(XSA)
$(XSA): $(BIT)
	$(call vivado,$(OUT),$(LOGS)/xsa.log,$(BOARD_DIR)/tcl/run.tcl,STEP=xsa $(TCLARGS))

reports: $(OUT)/reports/summary.tsv
$(OUT)/reports/summary.tsv: $(BIT)
	$(call vivado,$(OUT),$(LOGS)/reports.log,$(BOARD_DIR)/tcl/run.tcl,STEP=reports $(TCLARGS))
	@cat $@

# ---- Checks -----------------------------------------------------------------
# An accelerator interrupt on IRQ_F2P[2] (ACCEL_IRQ != none) widens IRQ_F2P,
# which Vivado reports as PCW_NUM_F2P_INTR_INPUTS = 3: the only PS7 parameter
# allowed to differ from V9.
check: check-ps7 check-timing $(if $(filter v9,$(PROFILE)),compare-v9)

check-ps7: $(XSA)
	@mkdir -p $(OUT)/reports; ign=""; grep -qx 'ACCEL_IRQ=none' $(OUT)/config.txt || ign="--ignore PCW_NUM_F2P_INTR_INPUTS"; \
	  $(PYTHON) $(BOARD_DIR)/check_ps7.py compare $(V9_XSA) $(XSA) $$ign | tee $(OUT)/reports/check_ps7.txt

check-timing: $(OUT)/reports/summary.tsv
	@awk -F'\t' '$$1=="WNS"{w=$$2} $$1=="WHS"{h=$$2} END{ \
	  printf "check-timing: WNS=%s ns WHS=%s ns\n", w, h; exit !(w>=0 && h>=0)}' $<

# Known, benign difference (docs/hardware-build.md): in the rebuild the
# boundary of axi_mem_intercon exposes 1-bit ID ports on M02/M03 wired to the
# HP2/HP3 ID inputs, while V9 has none; inside, all four master couplers are
# identical (512->64 bit downsizer + AXI4->AXI3 converter with ID_WIDTH 0).
V9_BENIGN_PORTS := 'axi_mem_intercon.M0[23]_AXI_*id' 'processing_system7_0.S_AXI_HP[23]_*ID'

compare-v9: $(XSA)
	@mkdir -p $(OUT)/reports
	$(PYTHON) $(BOARD_DIR)/compare_hwh.py $(V9_XSA) $(XSA) \
	  $(foreach p,$(V9_BENIGN_PORTS),--ignore-port $(p)) | tee $(OUT)/reports/compare_v9.txt

# ---- Boot files (scripts/release/make_bootbin.sh) ---------------------------
boot: $(OUT)/boot/BOOT.BIN
bitbin: $(OUT)/boot/BOOT.BIN
$(OUT)/boot/BOOT.BIN: $(BIT) $(REPO)/scripts/release/make_bootbin.sh $(REPO)/scripts/release/bootbin.py
	VIVADO_SETTINGS=$(VIVADO_SETTINGS) $(REPO)/scripts/release/make_bootbin.sh \
	  --ref $(V9_BOOTBIN) --bit $(BIT) --out $(OUT)/boot

# ---- Maintenance --------------------------------------------------------------
# Regenerate ps7_v9.tcl from the V9 export (needs Vivado for the PS7 defaults).
ps7-tcl: | $(BUILD)/.gitignore
	$(call vivado,$(BUILD)/fpga/ps7,$(BUILD)/fpga/ps7/ps7_defaults.log,\
	  $(BOARD_DIR)/tcl/ps7_defaults.tcl,OUT=$(BUILD)/fpga/ps7/ps7_defaults.tsv)
	$(PYTHON) $(BOARD_DIR)/check_ps7.py extract $(V9_XSA) \
	  --defaults $(BUILD)/fpga/ps7/ps7_defaults.tsv -o $(BOARD_DIR)/ps7_v9.tcl

test:
	$(PYTHON) -m pytest -q $(BOARD_DIR)/tests $(REPO)/scripts/release/tests

clean:
	rm -rf $(OUT)
