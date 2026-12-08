# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# cocotb + GHDL regression of the AXI-HDC-Accelerator.
#
#   make -C sim smoke                  AXI-Lite smoke test (register 0x2C reads SIMD)
#   make -C sim char                   characterisation suite on one configuration
#   make -C sim bugs                   audit bug reproductions (strict expected failures on v1)
#   make -C sim unit                   unit tests of the v1 functional units (through wrappers)
#   make -C sim golden                 hdcref golden vectors (tests/vectors) through the RTL
#   make -C sim ci                     CI-reduced suite (< 10 minutes)
#   make -C sim -j4 full               every suite on every configuration of the matrix
#   make -C sim report                 summary of every JUnit file in build/sim/results
#   make -C sim bsc                    BSC algebra of the operations (sim/unit/v2/test_bsc_algebra.py)
#   make -C sim contract RTL=v2        the v2 control contract (sim/top/test_contract.py)
#   make -C sim cycles RTL=v2          cycles per instruction = docs/microarchitecture.md section 12
#   make -C sim -j3 matrix-v2 RTL=v2   every v2 suite on SIMD {4,8,16,32} x CB {4,8,16,32} x AW {16,20}
#   make -C sim xsim RTL=v2            smoke + bsc recorded on GHDL, replayed on xsim (rtl/)
#   make -C sim xsim-netlist RTL=v2    the same on the post-synthesis functional netlist
#
# Parameters: SIMD CB AW SPM_NUM SEED CASES RTL (v1 = hdl/) PERF (performance counters),
# TESTCASE (one test), HDC_RUN_FATAL=1 (also run the bug tests that stop the simulator on v1),
# TRACE=1 (v2: record the pins into build/sim/trace/<run>.trc for the xsim replay).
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
RTL     ?= v1
PERF    ?= true
# The two configurations of every gate (a small one and the Zybo one).
GATE_MATRIX ?= s4_cb4_aw16 s16_cb16_aw16

PYTHON  ?= python3
CHECK   := $(PYTHON) $(SIM_DIR)/scripts/check_results.py

# --- RTL under test ---------------------------------------------------------------------------
# Sources of rtl/, in the order of rtl/sources.f.
RTL_SOURCES := $(addprefix $(REPO)/rtl/, $(shell grep -E '^[A-Za-z]' $(REPO)/rtl/sources.f))
# v1 = the legacy RTL in hdl/ (characterisation baseline). The restructured RTL of P3 adds its
# own block here (sources, top level, protocol) and is selected with RTL=v2 (the name P2 gave
# it; the FPGA flow of P5 calls the same sources RTL=rtl).
ifeq ($(RTL),v1)
V1_HDL := $(REPO)/hdl
TOP_SOURCES := $(addprefix $(V1_HDL)/, Packages/HDC_PKG.vhd \
  Controllers/mappings.vhd Controllers/axi_regs.vhd Controllers/exec_ctrl.vhd \
  Controllers/exception_ctrl.vhd Controllers/pipeline_ctrl.vhd \
  FUs/binding_unit.vhd FUs/bundling_unit.vhd FUs/clipping_unit.vhd \
  FUs/similarity_unit.vhd FUs/search_unit.vhd \
  HDC_Scratchpad_Memory.vhd HDC_Scratchpad_Memory_Interface.vhd \
  HDC_HW_Accelerator_v1_0_S00_AXI.vhd HDC_HW_Accelerator_v1_0.vhd \
  HDC_HW_Accelerator_v1_0_wrapper.vhd)
TOP_LEVEL    := hdc_hw_accelerator_v1_0_wrapper
TOP_GENERICS := -gSIMD=$(SIMD) -gCOUNTER_BITS=$(CB) -gADDR_WIDTH=$(AW) -gSPM_NUM=$(SPM_NUM) \
                -gPERFORMANCE_COUNTER=$(PERF)
PROTOCOL     ?= v1safe
LAYOUT       ?= v1
else ifeq ($(RTL),v2)
# v2 = the RTL in rtl/ (P3: same behaviour as v1; P4.2: the fixes). Driven with the STATUS
# protocol of v2 from P4.2.5 (PROTOCOL=v1safe still works: the v1 driver sequences).
TOP_SOURCES  := $(RTL_SOURCES)
TOP_LEVEL    := hdc_accel_top
TOP_GENERICS := -gSIMD=$(SIMD) -gCOUNTER_BITS=$(CB) -gADDR_WIDTH=$(AW) -gSPM_NUM=$(SPM_NUM) \
                -gPERFORMANCE_COUNTER=$(PERF)
PROTOCOL     ?= v2
LAYOUT       ?= v2
else
$(error RTL=$(RTL) is not defined; use v1 (hdl/) or v2 (rtl/))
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
        e2e hdl-unchanged contract regs matrix-v2 xsim xsim-netlist xsim-ghdl xsim-traces \
        unit-binding unit-bundling unit-clipping unit-similarity unit-search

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

# --- results-only lockstep of P4.2 (retired) -------------------------------------------------
# The harness that compared hdl/ and rtl/ on their results (sim/lockstep/hdc_lockstep_results.vhd,
# RTL=lockres, docs/verification.md section 10.4) was the reference of P4.2.1 to P4.2.5. From
# P4.2.6 rtl/ keeps its counters in the natural layout and v1 in the pi layout, so the harness
# has no reference left: its targets (lockres, lockres-selftest, gate-p4) run at commit
# c03edc1, the last commit before that fix. The files stay until P9.3 removes hdl/.

# --- cycle-by-cycle lockstep of P3 (retired) -----------------------------------------------
# The harness that compared hdl/ and rtl/ at every clock edge (sim/lockstep/hdc_lockstep.vhd,
# with its register fuzzer, fuzz_batch.sh and mutate.py) proved the P3 restructuring. From
# P4.2.1 rtl/ differs from v1 on purpose and that harness no longer elaborates against it; its
# targets (fuzz, lockstep, gate, fuzz-batch, mutants, lockstep-full) run at commit d9bbd04, the
# last commit before the first fix. The files stay until P9.3 removes hdl/.

# The lockstep reference must be the released v1: hdl/ identical to the tag v1.0.0, with no
# file that git does not track (untracked or ignored files are listed by ls-files -o).
hdl-unchanged:
	@git -C $(REPO) diff --quiet v1.0.0 -- hdl/ && \
	  test -z "$$(git -C $(REPO) ls-files -o -- hdl/)" && echo "hdl/ identical to v1.0.0" || \
	  { echo "hdl/ differs from v1.0.0 or has untracked files: the lockstep reference is not v1"; \
	    git -C $(REPO) ls-files -o -- hdl/; exit 1; }

# --- unit tests of the v1 functional units (P2.5) ----------------------------------------------
V1_PKG := $(REPO)/hdl/Packages/HDC_PKG.vhd
UNIT_GENERICS := -gSIMD=$(SIMD) -gCOUNTER_BITS=$(CB)

ifeq ($(RTL),v2)
# The functional units of rtl/fu/ share one interface: one test module drives any of them.
unit: unit-v2-bind unit-v2-bundle unit-v2-clip unit-v2-sim unit-v2-search
unit-v2-%: EXTRA_ENV = HDC_FU=$*
unit-v2-%:
	$(call cocotb_run,fu_$*,hdc_fu_$*,test_fu_v2,$(SIM_DIR)/unit/v2,$(REPO)/rtl/hdc_pkg.vhd $(REPO)/rtl/fu/hdc_fu_$*.vhd,$(UNIT_GENERICS))
else
unit: unit-binding unit-bundling unit-clipping unit-similarity unit-search
endif

unit-binding:
	$(call cocotb_run,unit_binding,hdc_v1_binding_wrap,test_binding_v1,$(SIM_DIR)/unit/binding,$(V1_PKG) $(REPO)/hdl/FUs/binding_unit.vhd $(SIM_DIR)/wrappers/hdc_v1_binding_wrap.vhd,$(UNIT_GENERICS))
unit-bundling:
	$(call cocotb_run,unit_bundling,hdc_v1_bundling_wrap,test_bundling_v1,$(SIM_DIR)/unit/bundling,$(V1_PKG) $(REPO)/hdl/FUs/bundling_unit.vhd $(SIM_DIR)/wrappers/hdc_v1_bundling_wrap.vhd,$(UNIT_GENERICS))
unit-clipping:
	$(call cocotb_run,unit_clipping,hdc_v1_clipping_wrap,test_clipping_v1,$(SIM_DIR)/unit/clipping,$(V1_PKG) $(REPO)/hdl/FUs/clipping_unit.vhd $(SIM_DIR)/wrappers/hdc_v1_clipping_wrap.vhd,$(UNIT_GENERICS))
unit-similarity:
	$(call cocotb_run,unit_similarity,hdc_v1_similarity_wrap,test_similarity_v1,$(SIM_DIR)/unit/similarity,$(V1_PKG) $(REPO)/hdl/FUs/similarity_unit.vhd $(SIM_DIR)/wrappers/hdc_v1_similarity_wrap.vhd,$(UNIT_GENERICS))
unit-search:
	$(call cocotb_run,unit_search,hdc_v1_search_wrap,test_search_v1,$(SIM_DIR)/unit/search,$(V1_PKG) $(REPO)/hdl/FUs/search_unit.vhd $(SIM_DIR)/wrappers/hdc_v1_search_wrap.vhd,$(UNIT_GENERICS))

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
