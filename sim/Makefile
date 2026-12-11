# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# cocotb + GHDL regression of the AXI-HDC-Accelerator.
#
#   make -C sim smoke                  AXI-Lite smoke test (register 0x2C reads SIMD)
#   make -C sim char                   characterisation suite on one configuration
#   make -C sim bugs                   reproductions of the audit bugs of v1 (all fixed in v2)
#   make -C sim unit                   unit tests of the functional units of rtl/fu/
#   make -C sim golden                 hdcref golden vectors (tests/vectors) through the RTL
#   make -C sim ci                     CI-reduced suite (< 10 minutes)
#   make -C sim -j4 full               every suite on every configuration of the matrix
#   make -C sim report                 summary of every JUnit file in build/sim/results
#   make -C sim bsc                    BSC algebra of the operations (sim/unit/v2/test_bsc_algebra.py)
#   make -C sim contract               the v2 control contract (sim/top/test_contract.py)
#   make -C sim cycles                 cycles per instruction = docs/microarchitecture.md section 12
#   make -C sim -j3 matrix-v2          every suite on SIMD {4,8,16,32} x CB {4,8,16,32} x AW {16,20}
#   make -C sim xsim                   smoke + bsc recorded on GHDL, replayed on xsim (rtl/)
#   make -C sim xsim-netlist           the same on the post-synthesis functional netlist
#
# Parameters: SIMD CB AW SPM_NUM SEED CASES PERF (performance counters), TESTCASE (one test),
# TRACE=1 (record the pins into build/sim/trace/<run>.trc for the xsim replay).
# RTL=v2 is the only RTL: the v1 RTL (hdl/), its unit tests and the lockstep benches were removed
# in v2.0.0 and stay at the tag v1.0.0 (and, for the benches, at the commits cited in
# docs/verification.md).
# Results: JUnit XML in build/sim/results/, cycle counts in build/sim/cycles_<RTL>.json.
# Requires `source ~/opt/hdl-tools.env` (GHDL 4.1 mcode, cocotb 1.9.2, cocotbext-axi 0.1.28).

SIM_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
REPO    := $(abspath $(SIM_DIR)/..)
BUILD   ?= $(REPO)/build/sim

SIMD    ?= 16
CB      ?= 16
AW      ?= 16
SPM_NUM ?= 4
SEED    ?= 1
CASES   ?= 200
RTL     ?= v2
PERF    ?= true
# The two configurations of every gate (a small one and the Zybo one).
GATE_MATRIX ?= s4_cb4_aw16 s16_cb16_aw16

PYTHON  ?= python3
CHECK   := $(PYTHON) $(SIM_DIR)/scripts/check_results.py

# --- RTL under test ---------------------------------------------------------------------------
# Sources of rtl/, in the order of rtl/sources.f.
RTL_SOURCES := $(addprefix $(REPO)/rtl/, $(shell grep -E '^[A-Za-z]' $(REPO)/rtl/sources.f))
# v2 = the RTL in rtl/, driven with the STATUS protocol of v2 (PROTOCOL=v1safe still works: the
# instruction sequences of the v1 driver, kept for the bug reproductions).
ifeq ($(RTL),v2)
TOP_SOURCES  := $(RTL_SOURCES)
TOP_LEVEL    := hdc_accel_top
TOP_GENERICS := -gSIMD=$(SIMD) -gCOUNTER_BITS=$(CB) -gADDR_WIDTH=$(AW) -gSPM_NUM=$(SPM_NUM) \
                -gPERFORMANCE_COUNTER=$(PERF)
PROTOCOL     ?= v2
LAYOUT       ?= v2
else
$(error RTL=$(RTL): only RTL=v2 (rtl/) exists; the v1 RTL (hdl/) is at the tag v1.0.0)
endif

CFG := s$(SIMD)_cb$(CB)_aw$(AW)

# One cocotb run: $(call cocotb_run,<suite>,<toplevel>,<module>,<test dir>,<sources>,<generics>)
# Every run gets its own GHDL work directory, so runs of different configurations can go in
# parallel (make -j). The JUnit file is checked afterwards: cocotb itself always exits 0.
define cocotb_run
	@mkdir -p $(BUILD)/results $(BUILD)/cycles $(BUILD)/logs $(if $(TRACE),$(BUILD)/trace)
	$(if $(TRACE),@rm -f $(BUILD)/trace/$(1)_$(RTL)_$(CFG).trc)
	@echo "=== $(1) [$(RTL) $(CFG) seed=$(SEED)]"
	@start=$$(date +%s); \
	$(MAKE) --no-print-directory -f $(SIM_DIR)/cocotb.mk \
	  SIM_DIR=$(SIM_DIR) REPO=$(REPO) BUILD=$(BUILD) \
	  RUN_NAME=$(1)_$(RTL)_$(CFG) TOPLEVEL=$(2) MODULE=$(3) TEST_DIR=$(4) \
	  VHDL_SOURCES="$(5)" GENERICS="$(6)" $(EXTRA_LIBS) $(EXTRA_ENV) \
	  HDC_SIMD=$(SIMD) HDC_CB=$(CB) HDC_AW=$(AW) HDC_SPM_NUM=$(SPM_NUM) HDC_RTL=$(RTL) \
	  HDC_PROTOCOL=$(PROTOCOL) HDC_LAYOUT=$(LAYOUT) HDC_CASES=$(CASES) HDC_SUITE=$(1) HDC_PERF=$(PERF) \
	  RANDOM_SEED=$(SEED) TESTCASE=$(TESTCASE) HDC_FUZZ_ACTIONS=$(FUZZ_ACTIONS) \
	  $(if $(TRACE),HDC_TRACE=$(BUILD)/trace/$(1)_$(RTL)_$(CFG).trc) \
	  > $(BUILD)/logs/$(1)_$(RTL)_$(CFG).log 2>&1; \
	rc=$$?; end=$$(date +%s); \
	echo "    $$((end - start)) s, log $(BUILD)/logs/$(1)_$(RTL)_$(CFG).log"; \
	if [ $$rc -ne 0 ]; then tail -n 40 $(BUILD)/logs/$(1)_$(RTL)_$(CFG).log; exit $$rc; fi; \
	$(CHECK) $(BUILD)/results/$(1)_$(RTL)_$(CFG).xml
endef

.PHONY: help smoke char bugs golden bsc unit ci full report cycles cycles-merge clean lint generics structure \
        e2e contract regs matrix-v2 xsim xsim-netlist xsim-ghdl xsim-traces

help:
	@sed -n '4,20p' $(SIM_DIR)/Makefile | sed 's/^# \{0,1\}//'

smoke:
	$(call cocotb_run,smoke,$(TOP_LEVEL),test_smoke,$(SIM_DIR)/top,$(TOP_SOURCES),$(TOP_GENERICS))

# On v2 every instruction measured must also lie on the cycle formulas (check_cycles.py).
char:
	@rm -f $(BUILD)/cycles/char_$(RTL)_$(CFG).json
	$(call cocotb_run,char,$(TOP_LEVEL),test_characterization,$(SIM_DIR)/top,$(TOP_SOURCES),$(TOP_GENERICS))
	@$(PYTHON) $(SIM_DIR)/scripts/merge_cycles.py $(BUILD)/cycles $(BUILD)/cycles_$(RTL).json
	$(if $(filter v2,$(RTL)),@$(PYTHON) $(SIM_DIR)/scripts/check_cycles.py $(BUILD)/cycles/char_$(RTL)_$(CFG).json)

bugs:
	$(call cocotb_run,bugs,$(TOP_LEVEL),test_bugs,$(SIM_DIR)/top,$(TOP_SOURCES),$(TOP_GENERICS))

golden:
	$(call cocotb_run,golden,$(TOP_LEVEL),test_golden,$(SIM_DIR)/top,$(TOP_SOURCES),$(TOP_GENERICS))

# BSC algebra of the accelerator (sim/unit/v2/test_bsc_algebra.py): the HDC rules every
# operation must obey, checked through AXI on the top level and bit-exact against hdcref.
bsc:
	$(call cocotb_run,bsc,$(TOP_LEVEL),test_bsc_algebra,$(SIM_DIR)/unit/v2,$(TOP_SOURCES),$(TOP_GENERICS))

# The v2 control contract on the top level (sim/top/test_contract.py; v2 hardware only) and the
# unit tests of the register file (sim/unit/v2/test_regs_v2.py).
contract:
	$(call cocotb_run,contract,$(TOP_LEVEL),test_contract,$(SIM_DIR)/top,$(TOP_SOURCES),$(TOP_GENERICS))

# Cycles per instruction = the formulas of docs/microarchitecture.md section 12 (v2 hardware
# only; sim/top/test_cycles.py), and every instruction the characterisation measured
# (sim/scripts/check_cycles.py on build/sim/cycles/char_v2_<configuration>.json, if present).
cycles:
	$(call cocotb_run,cycles,$(TOP_LEVEL),test_cycles,$(SIM_DIR)/top,$(TOP_SOURCES),$(TOP_GENERICS))

# End to end: the Iris classifier on the RTL equals hdcref, bit by bit (v2 hardware only).
e2e:
	$(call cocotb_run,e2e,$(TOP_LEVEL),test_e2e_iris,$(SIM_DIR)/top,$(TOP_SOURCES),$(TOP_GENERICS))

regs:
	$(call cocotb_run,regs,hdc_axil_regs,test_regs_v2,$(SIM_DIR)/unit/v2,$(REPO)/rtl/hdc_regmap_pkg.vhd $(REPO)/rtl/axi/hdc_axil_regs.vhd,-gSIMD=$(SIMD) -gSPM_NUM=$(SPM_NUM) -gCOUNTER_BITS=$(CB) -gADDR_WIDTH=$(AW) -gPERFORMANCE_COUNTER=$(PERF))

# --- unit tests of the functional units --------------------------------------------------------
# The functional units of rtl/fu/ share one interface: one test module drives any of them.
UNIT_GENERICS := -gSIMD=$(SIMD) -gCOUNTER_BITS=$(CB)
unit: unit-v2-bind unit-v2-bundle unit-v2-clip unit-v2-sim unit-v2-search
unit-v2-%: EXTRA_ENV = HDC_FU=$*
unit-v2-%:
	$(call cocotb_run,fu_$*,hdc_fu_$*,test_fu_v2,$(SIM_DIR)/unit/v2,$(REPO)/rtl/hdc_pkg.vhd $(REPO)/rtl/fu/hdc_fu_$*.vhd,$(UNIT_GENERICS))

# --- lint: GHDL -Wall on rtl/, any warning is an error ------------------------------------------
LINT_DIR := $(BUILD)/lint
lint:
	@mkdir -p $(LINT_DIR)
	@cd $(LINT_DIR) && rm -f *.cf && out=$$(for f in $(RTL_SOURCES); do \
	  ghdl -a --std=08 -Wall --workdir=$(LINT_DIR) $$f 2>&1; done; \
	  ghdl -e --std=08 -Wall --workdir=$(LINT_DIR) -gSIMD=$(SIMD) -gCOUNTER_BITS=$(CB) \
	    -gADDR_WIDTH=$(AW) hdc_accel_top 2>&1); \
	if [ -n "$$out" ]; then echo "$$out"; echo "lint: FAIL (GHDL -Wall output above)"; exit 1; \
	else echo "lint: GHDL -Wall clean on $(words $(RTL_SOURCES)) files (SIMD=$(SIMD) CB=$(CB) AW=$(AW))"; fi

# --- structure: no v1 leftovers in rtl/ (P4.2.10) ------------------------------------------------
structure:
	@python3 $(SIM_DIR)/scripts/check_structure.py $(REPO)

# --- generics: the elaboration checks of hdc_accel_top (P4.2.9) ---------------------------------
generics:
	@bash $(SIM_DIR)/scripts/check_generics.sh $(BUILD)/generics $(RTL_SOURCES)

# --- configuration matrix --------------------------------------------------------------------
# P2.3: SIMD {4, 8, 16, 32} x CB {4, 8, 16} x AW 16, plus AW 20 on SIMD 16.
MATRIX := $(foreach s,4 8 16 32,$(foreach c,4 8 16,s$(s)_cb$(c)_aw16)) \
          s16_cb4_aw20 s16_cb8_aw20 s16_cb16_aw20
cfg_word = $(patsubst $(2)%,%,$(word $(3),$(subst _, ,$(1))))
cfg_args = SIMD=$(call cfg_word,$(1),s,1) CB=$(call cfg_word,$(1),cb,2) AW=$(call cfg_word,$(1),aw,3)

# <suite>@<configuration>: one suite on one configuration, e.g. make bsc@s8_cb4_aw20 RTL=v2.
ALL_SUITES := smoke char bugs golden unit bsc contract e2e regs cycles
$(foreach t,$(ALL_SUITES),$(eval $(t)@%: ; @$$(MAKE) --no-print-directory -f $$(SIM_DIR)/Makefile $(t) $$(call cfg_args,$$*)))

# The functional units do not depend on ADDR_WIDTH: AW 16 only (CB 32 since P4.3).
UNIT_MATRIX := $(foreach s,4 8 16 32,$(foreach c,4 8 16 32,s$(s)_cb$(c)_aw16))

# --- v2 configuration matrix (P4.3) ------------------------------------------------------------
# SIMD {4, 8, 16, 32} x CB {4, 8, 16, 32} x AW {16, 20}: 32 configurations, all legal for the
# generic checks of hdc_accel_top (the AW/SIMD bound 2*AW - log2(4*SIMD) <= 37 first bites at
# SIMD 1 with AW 20, outside the matrix: make generics). The BSC algebra and Iris come first.
# make -C sim -j3 matrix-v2 RTL=v2 CASES=1000
V2_MATRIX := $(foreach s,4 8 16 32,$(foreach c,4 8 16 32,$(foreach a,16 20,s$(s)_cb$(c)_aw$(a))))
V2_SUITES := bsc e2e cycles regs smoke contract bugs golden char
matrix-v2:
	@test "$(RTL)" = v2 || { echo "matrix-v2 needs RTL=v2"; exit 1; }
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile -k \
	  $(foreach t,$(V2_SUITES),$(addprefix $(t)@,$(V2_MATRIX))) $(addprefix unit@,$(UNIT_MATRIX)); \
	  rc=$$?; $(PYTHON) $(SIM_DIR)/scripts/merge_cycles.py $(BUILD)/cycles $(BUILD)/cycles_$(RTL).json; \
	  $(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile report; exit $$rc

# Every suite on every configuration. The cycle file is rebuilt at the end because parallel
# char runs may each have merged a partial view.
full: $(addprefix smoke@,$(MATRIX)) $(addprefix char@,$(MATRIX)) $(addprefix bugs@,$(MATRIX)) \
      $(addprefix golden@,$(MATRIX)) $(addprefix unit@,$(UNIT_MATRIX))
	@$(PYTHON) $(SIM_DIR)/scripts/merge_cycles.py $(BUILD)/cycles $(BUILD)/cycles_$(RTL).json
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile report

# CI-reduced suite: the Zybo configuration in full, two corner configurations with fewer
# random cases, the bug reproductions on the Zybo configuration, the unit tests on one
# configuration and the golden vectors. Budget: 10 minutes on one core.
CI_CASES ?= 40
ci:
	@start=$$(date +%s); \
	$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile smoke && \
	$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile unit SIMD=16 CB=16 && \
	$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile golden SIMD=16 CB=16 AW=16 && \
	$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile char SIMD=16 CB=16 AW=16 CASES=$(CI_CASES) && \
	$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile char SIMD=4 CB=4 AW=16 CASES=$(CI_CASES) && \
	$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile char SIMD=32 CB=8 AW=16 CASES=$(CI_CASES) && \
	$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile bugs SIMD=16 CB=16 AW=16 && \
	end=$$(date +%s) && echo "CI-reduced suite: $$((end - start)) s"

report:
	@$(PYTHON) $(SIM_DIR)/scripts/check_results.py --summary $(BUILD)/results/*.xml

# --- xsim (P4.4) -------------------------------------------------------------------------------
# cocotb 1.9 does not support the Vivado simulator: smoke and bsc run on GHDL with the pins
# recorded (TRACE=1, sim/cocotb/hdc_tb/trace.py), then sim/xsim/hdc_replay_tb.vhd replays each
# trace on xsim against rtl/ (xsim) or the post-synthesis functional netlist (xsim-netlist) and
# checks every output at every falling clock edge. Default configuration: the Zybo one.
XSIM_SUITES ?= smoke bsc
xsim-traces:
	@test "$(RTL)" = v2 || { echo "the xsim replay needs RTL=v2"; exit 1; }
	@for s in $(XSIM_SUITES); do $(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile $$s TRACE=1 || exit 1; done
xsim xsim-netlist xsim-ghdl: xsim-traces
	@mode=$(patsubst xsim-%,%,$(patsubst xsim,xsim-rtl,$@)); \
	for s in $(XSIM_SUITES); do echo "=== replay $$s on $$mode [$(CFG)]"; \
	  bash $(SIM_DIR)/xsim/run_xsim.sh $$mode $(BUILD)/trace/$${s}_$(RTL)_$(CFG).trc $(SIMD) $(CB) $(AW) \
	    || exit 1; done

cycles-merge:
	@$(PYTHON) $(SIM_DIR)/scripts/merge_cycles.py $(BUILD)/cycles $(BUILD)/cycles_$(RTL).json

clean:
	rm -rf $(BUILD)
