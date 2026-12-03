# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Hardware build for the Digilent Zybo Z7-20 with Vivado 2022.1.
#
#   make -C fpga/zybo-z7-20 bitstream SIMD=16 RTL=hdl     # rebuild V9 from hdl/
#   make -C fpga/zybo-z7-20 all       SIMD=16 RTL=hdl     # + xsa, reports, checks, boot files
#   make -C fpga/zybo-z7-20 bd-check  RTL=hdl STREAM_RESET=gpio CONFIG=x   # block design only
#
# Outputs in build/fpga/<CONFIG>/ (CONFIG = <RTL>-simd<SIMD>-cb<CB>-aw<AW>).
# See docs/hardware-build.md for prerequisites, targets and outputs.

SHELL       := /bin/bash
.SHELLFLAGS := -eo pipefail -c
.DELETE_ON_ERROR:
.SUFFIXES:

# Vivado 2022.1: "vivado" on PATH, otherwise sourced from VIVADO_SETTINGS.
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
# A profile other than the default of the RTL tree gets its own directory.
CONFIG  ?= $(RTL)-simd$(SIMD)-cb$(CB)-aw$(AW)$(if $(filter-out $(if $(filter hdl,$(RTL)),v9,v2),$(PROFILE)),-$(PROFILE))

# Run settings (no effect on the design; changing them reruns from impl on).
THREADS             ?= 4
# Strategy of impl_1: "default" (Vivado Implementation Defaults) or a Vivado
# strategy name without spaces, e.g. Performance_Explore.
IMPL_STRATEGY       ?= default
# 1: run phys_opt_design after route_design (the legacy RTL needs it at 90.909 MHz).
POST_ROUTE_PHYS_OPT ?= 1
# 1: build the bitstream and boot files even if WNS or WHS < 0.
ALLOW_TIMING_FAILURE ?= 0

# Profile keys (configs/$(PROFILE).tcl) that may be overridden: KEY=VALUE.
OVERRIDABLE := SPM_NUM PERF DMA_LEN_WIDTH ACCEL_IRQ FIFO_DEPTH DMA_BURST FCLK0_MHZ IP_VLNV STREAM_RESET

OUT       := $(BUILD)/fpga/$(CONFIG)
IP_REPO   := $(OUT)/ip
LOGS      := $(OUT)/logs
PROJECT   := hdc_zybo
BIT       := $(OUT)/$(PROJECT).bit
XSA       := $(OUT)/$(PROJECT).xsa
SUMMARY   := $(OUT)/reports/summary.tsv
TIMING_OK := $(OUT)/reports/timing.ok

# Reference V9 artefacts (moved to the release attachments in v2.0.0).
V9_XSA     ?= $(REPO)/petalinux/hw/ZYNQ_HDC_HW_ACCL_V9.xsa
V9_BOOTBIN ?= $(REPO)/petalinux/boot/BOOT.BIN

DESIGN_ARGS := PROFILE=$(PROFILE) RTL=$(RTL) SIMD=$(SIMD) CB=$(CB) AW=$(AW) \
               OUT=$(OUT) IP_REPO=$(IP_REPO) \
               $(foreach k,$(OVERRIDABLE),$(if $($(k)),$(k)=$($(k))))
RUN_ARGS    := THREADS=$(THREADS) IMPL_STRATEGY=$(IMPL_STRATEGY) \
               POST_ROUTE_PHYS_OPT=$(POST_ROUTE_PHYS_OPT)
TCLARGS     := $(DESIGN_ARGS) $(RUN_ARGS)

RTL_SOURCES := $(shell find $(REPO)/$(RTL) -name '*.vhd' 2>/dev/null)
FLOW_FILES  := $(BOARD_DIR)/bd.tcl $(BOARD_DIR)/ps7_v9.tcl \
               $(wildcard $(BOARD_DIR)/configs/*.tcl) \
               $(wildcard $(BOARD_DIR)/constraints/*.xdc) \
               $(BOARD_DIR)/tcl/common.tcl $(BOARD_DIR)/tcl/project.tcl

# $(call vivado,<work dir>,<log file>,<script>,<tclargs>)
define vivado
	@mkdir -p $(1) $(dir $(2))
	if ! command -v vivado >/dev/null 2>&1; then \
	  [ -f $(VIVADO_SETTINGS) ] || { echo "vivado not on PATH and $(VIVADO_SETTINGS) missing" >&2; exit 1; }; \
	  source $(VIVADO_SETTINGS) >/dev/null; \
	fi; \
	cd $(1) && vivado -mode batch -notrace -nojournal -log $(2) -source $(3) -tclargs $(4)
endef

# Expected differences against V9 of this configuration: expected/v9-rebuild.txt
# plus expected/<key>.txt for every design key that differs from configs/v9.tcl
# (OUT/v9_deltas.txt, written by the project step).  A key without a file is an
# error: every deviation from V9 must be listed and reviewed.
expected_args = [ -f $(OUT)/v9_deltas.txt ] || { echo "$(OUT)/v9_deltas.txt missing" >&2; exit 1; }; \
  exp="--config $(OUT)/config.txt --expected $(BOARD_DIR)/expected/v9-rebuild.txt"; \
  for k in $$(cat $(OUT)/v9_deltas.txt); do \
    f=$(BOARD_DIR)/expected/$$(echo $$k | tr A-Z a-z).txt; \
    [ -f $$f ] || { echo "no expected-differences file $$f for $$k" >&2; exit 1; }; \
    exp="$$exp --expected $$f"; \
  done

.PHONY: help ip project synth impl bitstream xsa reports check check-ps7 \
        check-timing compare-v9 bd-check boot bitbin all ps7-tcl test clean

help:
	@echo "Targets: ip project synth impl reports bitstream xsa check boot all bd-check ps7-tcl test clean"
	@echo "Variables: RTL=$(RTL) SIMD=$(SIMD) CB=$(CB) AW=$(AW) PROFILE=$(PROFILE) THREADS=$(THREADS)"
	@echo "           IMPL_STRATEGY=$(IMPL_STRATEGY) POST_ROUTE_PHYS_OPT=$(POST_ROUTE_PHYS_OPT) ALLOW_TIMING_FAILURE=$(ALLOW_TIMING_FAILURE)"
	@echo "Output: $(OUT)"

all: bitstream xsa reports check boot

# ---- Build steps ------------------------------------------------------------
$(BUILD)/.gitignore:
	@mkdir -p $(BUILD) && printf '*\n' > $@

# Stamps rewritten only when their content changes: design arguments (any
# change re-creates the IP and the project) and implementation settings.
$(OUT)/config.args: FORCE | $(BUILD)/.gitignore
	@mkdir -p $(OUT)
	@echo '$(DESIGN_ARGS)' | cmp -s - $@ || echo '$(DESIGN_ARGS)' > $@
$(OUT)/impl.args: FORCE | $(BUILD)/.gitignore
	@mkdir -p $(OUT)
	@echo 'IMPL_STRATEGY=$(IMPL_STRATEGY) POST_ROUTE_PHYS_OPT=$(POST_ROUTE_PHYS_OPT)' | cmp -s - $@ || \
	  echo 'IMPL_STRATEGY=$(IMPL_STRATEGY) POST_ROUTE_PHYS_OPT=$(POST_ROUTE_PHYS_OPT)' > $@
# The list of RTL files: removing or renaming a source repackages the IP too.
$(OUT)/sources.list: FORCE | $(BUILD)/.gitignore
	@mkdir -p $(OUT)
	@echo '$(sort $(RTL_SOURCES))' | cmp -s - $@ || echo '$(sort $(RTL_SOURCES))' > $@
.PHONY: FORCE
FORCE:

# One IP repository per configuration (no sharing between concurrent jobs).
ip: $(IP_REPO)/component.xml
$(IP_REPO)/component.xml: $(RTL_SOURCES) $(REPO)/ip/package_ip.tcl $(BOARD_DIR)/tcl/ip.tcl \
                          $(OUT)/config.args $(OUT)/sources.list $(wildcard $(BOARD_DIR)/configs/*.tcl)
	$(call vivado,$(OUT),$(LOGS)/ip.log,$(BOARD_DIR)/tcl/ip.tcl,$(TCLARGS))

project: $(OUT)/.project.done
$(OUT)/.project.done: $(IP_REPO)/component.xml $(OUT)/config.args $(FLOW_FILES)
	@rm -f $(OUT)/.synth.done $(OUT)/.impl.done $(BIT) $(XSA)
	$(call vivado,$(OUT),$(LOGS)/project.log,$(BOARD_DIR)/tcl/project.tcl,$(TCLARGS))
	@touch $@

# run.tcl drives synthesis, implementation, reports and bitstream: a change to
# it reruns them all.
synth: $(OUT)/.synth.done
$(OUT)/.synth.done: $(OUT)/.project.done $(BOARD_DIR)/tcl/run.tcl
	$(call vivado,$(OUT),$(LOGS)/synth.log,$(BOARD_DIR)/tcl/run.tcl,STEP=synth $(TCLARGS))
	@touch $@

impl: $(OUT)/.impl.done
$(OUT)/.impl.done: $(OUT)/.synth.done $(OUT)/impl.args
	$(call vivado,$(OUT),$(LOGS)/impl.log,$(BOARD_DIR)/tcl/run.tcl,STEP=impl $(TCLARGS))
	@touch $@

reports: $(SUMMARY)
$(SUMMARY): $(OUT)/.impl.done
	$(call vivado,$(OUT),$(LOGS)/reports.log,$(BOARD_DIR)/tcl/run.tcl,STEP=reports $(TCLARGS))
	@cat $@

# Timing gate in front of the bitstream (and so of the XSA and boot files).
$(TIMING_OK): $(SUMMARY) FORCE
	@$(PYTHON) $(BOARD_DIR)/check_timing.py $(SUMMARY) --stamp $@ \
	  $(if $(filter 1,$(ALLOW_TIMING_FAILURE)),--allow-failure)

bitstream: $(BIT)
$(BIT): $(OUT)/.impl.done $(TIMING_OK)
	$(call vivado,$(OUT),$(LOGS)/bitstream.log,$(BOARD_DIR)/tcl/run.tcl,STEP=bitstream $(TCLARGS))

xsa: $(XSA)
$(XSA): $(BIT)
	$(call vivado,$(OUT),$(LOGS)/xsa.log,$(BOARD_DIR)/tcl/run.tcl,STEP=xsa $(TCLARGS))

# ---- Checks against V9 (every profile, with its expected differences) --------
check: check-ps7 check-timing compare-v9

check-ps7: $(XSA)
	@mkdir -p $(OUT)/reports; $(expected_args); \
	  $(PYTHON) $(BOARD_DIR)/check_ps7.py compare $(V9_XSA) $(XSA) $$exp | tee $(OUT)/reports/check_ps7.txt

# Strict, whatever ALLOW_TIMING_FAILURE says.
check-timing: $(SUMMARY)
	@$(PYTHON) $(BOARD_DIR)/check_timing.py $(SUMMARY)

compare-v9: $(XSA)
	@mkdir -p $(OUT)/reports; $(expected_args); \
	  $(PYTHON) $(BOARD_DIR)/compare_hwh.py $(V9_XSA) $(XSA) $$exp | tee $(OUT)/reports/compare_v9.txt

# Block design only (~1 min, no synthesis): project, a pre-synthesis XSA and
# both checks against V9 (no resources, no timing).  Integration test of the
# bd.tcl parameters.
bd-check: $(OUT)/.project.done
	$(call vivado,$(OUT),$(LOGS)/xsa-presynth.log,$(BOARD_DIR)/tcl/run.tcl,STEP=xsa-presynth $(TCLARGS))
	@mkdir -p $(OUT)/reports; $(expected_args); rc=0; \
	  $(PYTHON) $(BOARD_DIR)/check_ps7.py compare $(V9_XSA) $(OUT)/$(PROJECT)_presynth.xsa $$exp \
	    | tee $(OUT)/reports/bd_check_ps7.txt || rc=1; \
	  $(PYTHON) $(BOARD_DIR)/compare_hwh.py $(V9_XSA) $(OUT)/$(PROJECT)_presynth.xsa $$exp \
	    | tee $(OUT)/reports/bd_compare_v9.txt || rc=1; \
	  exit $$rc

# ---- Boot files (scripts/release/make_bootbin.sh) ---------------------------
boot: $(OUT)/boot/BOOT.BIN
bitbin: $(OUT)/boot/BOOT.BIN
$(OUT)/boot/BOOT.BIN: $(BIT) $(TIMING_OK) $(REPO)/scripts/release/make_bootbin.sh \
                      $(REPO)/scripts/release/bootbin.py
	VIVADO_SETTINGS=$(VIVADO_SETTINGS) $(REPO)/scripts/release/make_bootbin.sh \
	  --ref $(V9_BOOTBIN) --bit $(BIT) --out $(OUT)/boot

# ---- Maintenance --------------------------------------------------------------
# Regenerate ps7_v9.tcl from the V9 export (needs Vivado for the PS7 defaults).
ps7-tcl: | $(BUILD)/.gitignore
	$(call vivado,$(BUILD)/fpga/ps7,$(BUILD)/fpga/ps7/ps7_defaults.log,\
	  $(BOARD_DIR)/tcl/ps7_defaults.tcl,OUT=$(BUILD)/fpga/ps7/ps7_defaults.tsv)
	$(PYTHON) $(BOARD_DIR)/check_ps7.py extract $(V9_XSA) \
	  --defaults $(BUILD)/fpga/ps7/ps7_defaults.tsv -o $(BOARD_DIR)/ps7_v9.tcl

# -rs: list the reason of every skipped test.
test:
	$(PYTHON) -m pytest -q -rs $(BOARD_DIR)/tests $(REPO)/scripts/release/tests

clean:
	rm -rf $(OUT)
