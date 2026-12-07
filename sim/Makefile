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
#   make -C sim -j2 gate-p4            P4.2 gate: results-only lockstep against v1 (RTL=lockres)
#
# Parameters: SIMD CB AW SPM_NUM SEED CASES RTL (v1 = hdl/) PERF (performance counters),
# TESTCASE (one test), HDC_RUN_FATAL=1 (also run the bug tests that stop the simulator on v1).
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
# Source lists of both generations (the lockstep harness needs both).
V1_SOURCES  := $(addprefix $(REPO)/hdl/, Packages/HDC_PKG.vhd \
  Controllers/mappings.vhd Controllers/axi_regs.vhd Controllers/exec_ctrl.vhd \
  Controllers/exception_ctrl.vhd Controllers/pipeline_ctrl.vhd \
  FUs/binding_unit.vhd FUs/bundling_unit.vhd FUs/clipping_unit.vhd \
  FUs/similarity_unit.vhd FUs/search_unit.vhd \
  HDC_Scratchpad_Memory.vhd HDC_Scratchpad_Memory_Interface.vhd \
  HDC_HW_Accelerator_v1_0_S00_AXI.vhd HDC_HW_Accelerator_v1_0.vhd \
  HDC_HW_Accelerator_v1_0_wrapper.vhd)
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
# v2 = the restructured RTL in rtl/ (P3: same behaviour as v1, cycle by cycle).
TOP_SOURCES  := $(RTL_SOURCES)
TOP_LEVEL    := hdc_accel_top
TOP_GENERICS := -gSIMD=$(SIMD) -gCOUNTER_BITS=$(CB) -gADDR_WIDTH=$(AW) -gSPM_NUM=$(SPM_NUM) \
                -gPERFORMANCE_COUNTER=$(PERF)
PROTOCOL     ?= v1safe
LAYOUT       ?= v1
else ifeq ($(RTL),lockstep)
# lockstep = hdl/ (library hdc_v1) and rtl/ side by side, compared at every clock edge
# (sim/lockstep/hdc_lockstep.vhd). The harness outputs are those of v1.
TOP_SOURCES  := $(RTL_SOURCES) $(SIM_DIR)/lockstep/hdc_lockstep.vhd
TOP_LEVEL    := hdc_lockstep
TOP_GENERICS := -gSIMD=$(SIMD) -gCOUNTER_BITS=$(CB) -gADDR_WIDTH=$(AW) -gSPM_NUM=$(SPM_NUM) \
                -gPERFORMANCE_COUNTER=$(PERF)
EXTRA_LIBS   := VHDL_SOURCES_hdc_v1="$(V1_SOURCES)"
PROTOCOL     ?= v1safe
LAYOUT       ?= v1
else ifeq ($(RTL),lockres)
# lockres = hdl/ (library hdc_v1) and rtl/ compared on their results only, at the end of every
# instruction (sim/lockstep/hdc_lockstep_results.vhd, docs/verification.md section 10.4): the
# reference of the P4.2 fixes up to the removal of pi. The harness outputs are those of v1.
TOP_SOURCES  := $(RTL_SOURCES) $(SIM_DIR)/lockstep/hdc_lockstep_results.vhd
TOP_LEVEL    := hdc_lockstep_results
TOP_GENERICS := -gSIMD=$(SIMD) -gCOUNTER_BITS=$(CB) -gADDR_WIDTH=$(AW) -gSPM_NUM=$(SPM_NUM) \
                -gPERFORMANCE_COUNTER=$(PERF)
EXTRA_LIBS   := VHDL_SOURCES_hdc_v1="$(V1_SOURCES)"
PROTOCOL     ?= v1safe
LAYOUT       ?= v1
else
$(error RTL=$(RTL) is not defined; use v1 (hdl/), v2 (rtl/), lockstep or lockres (both))
endif

CFG := s$(SIMD)_cb$(CB)_aw$(AW)

# One cocotb run: $(call cocotb_run,<suite>,<toplevel>,<module>,<test dir>,<sources>,<generics>)
# Every run gets its own GHDL work directory, so runs of different configurations can go in
# parallel (make -j). The JUnit file is checked afterwards: cocotb itself always exits 0.
define cocotb_run
	@mkdir -p $(BUILD)/results $(BUILD)/cycles $(BUILD)/logs
	@echo "=== $(1) [$(RTL) $(CFG) seed=$(SEED)]"
	@start=$$(date +%s); \
	$(MAKE) --no-print-directory -f $(SIM_DIR)/cocotb.mk \
	  SIM_DIR=$(SIM_DIR) REPO=$(REPO) BUILD=$(BUILD) \
	  RUN_NAME=$(1)_$(RTL)_$(CFG) TOPLEVEL=$(2) MODULE=$(3) TEST_DIR=$(4) \
	  VHDL_SOURCES="$(5)" GENERICS="$(6)" $(EXTRA_LIBS) $(EXTRA_ENV) \
	  HDC_SIMD=$(SIMD) HDC_CB=$(CB) HDC_AW=$(AW) HDC_SPM_NUM=$(SPM_NUM) HDC_RTL=$(RTL) \
	  HDC_PROTOCOL=$(PROTOCOL) HDC_LAYOUT=$(LAYOUT) HDC_CASES=$(CASES) HDC_SUITE=$(1) HDC_PERF=$(PERF) \
	  RANDOM_SEED=$(SEED) TESTCASE=$(TESTCASE) HDC_FUZZ_ACTIONS=$(FUZZ_ACTIONS) \
	  HDC_LOCKSTEP_SELFTEST=$(if $(filter fuzzself lockres_fault,$(1)),1,0) \
	  > $(BUILD)/logs/$(1)_$(RTL)_$(CFG).log 2>&1; \
	rc=$$?; end=$$(date +%s); \
	echo "    $$((end - start)) s, log $(BUILD)/logs/$(1)_$(RTL)_$(CFG).log"; \
	if [ $$rc -ne 0 ]; then tail -n 40 $(BUILD)/logs/$(1)_$(RTL)_$(CFG).log; exit $$rc; fi; \
	$(CHECK) $(BUILD)/results/$(1)_$(RTL)_$(CFG).xml
endef

.PHONY: help smoke char bugs golden bsc unit ci full report cycles clean fuzz lockstep lockstep-selftest fuzz-selftest gate lint lockstep-full hdl-unchanged fuzz-batch mutants \
        lockres lockres-selftest gate-p4 \
        unit-binding unit-bundling unit-clipping unit-similarity unit-search

help:
	@sed -n '4,20p' $(SIM_DIR)/Makefile | sed 's/^# \{0,1\}//'

smoke:
	$(call cocotb_run,smoke,$(TOP_LEVEL),test_smoke,$(SIM_DIR)/top,$(TOP_SOURCES),$(TOP_GENERICS))

char:
	$(call cocotb_run,char,$(TOP_LEVEL),test_characterization,$(SIM_DIR)/top,$(TOP_SOURCES),$(TOP_GENERICS))
	@$(PYTHON) $(SIM_DIR)/scripts/merge_cycles.py $(BUILD)/cycles $(BUILD)/cycles_$(RTL).json

bugs:
	$(call cocotb_run,bugs,$(TOP_LEVEL),test_bugs,$(SIM_DIR)/top,$(TOP_SOURCES),$(TOP_GENERICS))

golden:
	$(call cocotb_run,golden,$(TOP_LEVEL),test_golden,$(SIM_DIR)/top,$(TOP_SOURCES),$(TOP_GENERICS))

# BSC algebra of the accelerator (sim/unit/v2/test_bsc_algebra.py): the HDC rules every
# operation must obey, checked through AXI on the top level and bit-exact against hdcref.
bsc:
	$(call cocotb_run,bsc,$(TOP_LEVEL),test_bsc_algebra,$(SIM_DIR)/unit/v2,$(TOP_SOURCES),$(TOP_GENERICS))

# --- results-only lockstep (P4.2, docs/verification.md section 10.4) --------------------------
#   lockres            characterisation on the results-only harness (hdl/ and rtl/ compared at
#                      the end of every instruction)
#   lockres-selftest   the results checker must catch a fault injected on the rtl/ side
#   gate-p4            the check of every P4.2 commit up to the removal of pi
lockres:
ifneq ($(RTL),lockres)
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile lockres RTL=lockres
else
	$(call cocotb_run,lockres_self,$(TOP_LEVEL),test_lockstep_results,$(SIM_DIR)/lockstep,$(TOP_SOURCES),$(TOP_GENERICS) -gSTOP_ON_MISMATCH=true)
	$(call cocotb_run,char,$(TOP_LEVEL),test_characterization,$(SIM_DIR)/top,$(TOP_SOURCES),$(TOP_GENERICS) -gSTOP_ON_MISMATCH=true)
endif

lockres@%:
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile lockres $(call cfg_args,$*)

lockres-selftest:
ifneq ($(RTL),lockres)
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile lockres-selftest RTL=lockres
else
	$(call cocotb_run,lockres_fault,$(TOP_LEVEL),test_lockstep_results,$(SIM_DIR)/lockstep,$(TOP_SOURCES),$(TOP_GENERICS) -gSTOP_ON_MISMATCH=false -gSELF_TEST=true)
endif

gate-p4: hdl-unchanged lockres-selftest $(addprefix lockres@,$(GATE_MATRIX))
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile report

# --- lockstep (P3): hdl/ and rtl/ side by side ----------------------------------------------
#   fuzz               register fuzzer on the harness (always built with RTL=lockstep)
#   lockstep           fuzzer, characterisation and bug reproductions on the harness
#   lockstep-selftest  the checker must detect a fault injected into rtl/ only
#   gate               the check of every P3 integration step (see GATE_MATRIX)
#   fuzz-batch         fuzzer seeds SEEDS_FIRST..SEEDS_LAST on GATE_MATRIX, with coverage
#   mutants            mutation test: every mutant of rtl/ must be caught
#   lockstep-full      the lockstep suites on every configuration of the matrix
FUZZ_ACTIONS ?= 400
fuzz:
ifneq ($(RTL),lockstep)
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile fuzz RTL=lockstep
else
	$(call cocotb_run,fuzz,$(TOP_LEVEL),test_lockstep_fuzz,$(SIM_DIR)/lockstep,$(TOP_SOURCES),$(TOP_GENERICS) -gSTOP_ON_MISMATCH=true)
endif

lockstep:
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile fuzz RTL=lockstep
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile char RTL=lockstep
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile bugs RTL=lockstep

lockstep@%:
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile lockstep $(call cfg_args,$*)

lockstep-selftest:
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile fuzz-selftest RTL=lockstep

fuzz-selftest: TESTCASE = test_lockstep_self_check
fuzz-selftest:
	$(call cocotb_run,fuzzself,$(TOP_LEVEL),test_lockstep_fuzz,$(SIM_DIR)/lockstep,$(TOP_SOURCES),$(TOP_GENERICS) -gSTOP_ON_MISMATCH=false -gSELF_TEST=true)

# Gate of every P3 integration step: checker self-test, then fuzzer, characterisation and bug
# reproductions on the harness, on a small and on the Zybo configuration.
gate: hdl-unchanged lockstep-selftest $(addprefix lockstep@,$(GATE_MATRIX))
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile report

# The lockstep reference must be the released v1: hdl/ identical to the tag v1.0.0, with no
# file that git does not track (untracked or ignored files are listed by ls-files -o).
hdl-unchanged:
	@git -C $(REPO) diff --quiet v1.0.0 -- hdl/ && \
	  test -z "$$(git -C $(REPO) ls-files -o -- hdl/)" && echo "hdl/ identical to v1.0.0" || \
	  { echo "hdl/ differs from v1.0.0 or has untracked files: the lockstep reference is not v1"; \
	    git -C $(REPO) ls-files -o -- hdl/; exit 1; }

# A batch of fuzzer runs with coverage (sim/lockstep/fuzz_batch.sh; SEEDS_FIRST..SEEDS_LAST on
# GATE_MATRIX, BATCH_ACTIONS actions each) and the mutation test of the verification
# (sim/lockstep/mutate.py: every mutant of rtl/ must be caught).
SEEDS_FIRST   ?= 1
SEEDS_LAST    ?= 50
BATCH_ACTIONS ?= 2000
fuzz-batch:
	CONFIGS="$(GATE_MATRIX)" ACTIONS=$(BATCH_ACTIONS) $(SIM_DIR)/lockstep/fuzz_batch.sh $(SEEDS_FIRST) $(SEEDS_LAST)
mutants:
	$(PYTHON) $(SIM_DIR)/lockstep/mutate.py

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

# --- configuration matrix --------------------------------------------------------------------
# P2.3: SIMD {4, 8, 16, 32} x CB {4, 8, 16} x AW 16, plus AW 20 on SIMD 16.
MATRIX := $(foreach s,4 8 16 32,$(foreach c,4 8 16,s$(s)_cb$(c)_aw16)) \
          s16_cb4_aw20 s16_cb8_aw20 s16_cb16_aw20
cfg_word = $(patsubst $(2)%,%,$(word $(3),$(subst _, ,$(1))))
cfg_args = SIMD=$(call cfg_word,$(1),s,1) CB=$(call cfg_word,$(1),cb,2) AW=$(call cfg_word,$(1),aw,3)

char@%:
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile char $(call cfg_args,$*)
bugs@%:
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile bugs $(call cfg_args,$*)
unit@%:
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile unit $(call cfg_args,$*)
golden@%:
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile golden $(call cfg_args,$*)
smoke@%:
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile smoke $(call cfg_args,$*)

# The functional units do not depend on ADDR_WIDTH: AW 16 only.
UNIT_MATRIX := $(foreach s,4 8 16 32,$(foreach c,4 8 16,s$(s)_cb$(c)_aw16))

# The lockstep suites on every configuration of the matrix.
lockstep-full: lockstep-selftest $(addprefix lockstep@,$(MATRIX))
	@$(MAKE) --no-print-directory -f $(SIM_DIR)/Makefile report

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

cycles:
	@$(PYTHON) $(SIM_DIR)/scripts/merge_cycles.py $(BUILD)/cycles $(BUILD)/cycles_$(RTL).json

clean:
	rm -rf $(BUILD)
