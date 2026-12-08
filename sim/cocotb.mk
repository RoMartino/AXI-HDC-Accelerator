# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# One cocotb simulation with GHDL. Called by sim/Makefile (target cocotb_run), which passes:
#   SIM_DIR REPO BUILD RUN_NAME TOPLEVEL MODULE TEST_DIR VHDL_SOURCES GENERICS and the HDC_*
#   variables read by the Python test bench (hdc_tb.env).

SIM           ?= ghdl
TOPLEVEL_LANG ?= vhdl

SIM_BUILD           := $(BUILD)/work/$(RUN_NAME)
COCOTB_RESULTS_FILE := $(BUILD)/results/$(RUN_NAME).xml

GHDL_ARGS += --std=08
# Generics are applied at elaboration, which the mcode backend does in "ghdl -r": one analysis
# per work directory serves any generic values. numeric_std warnings at time 0 (uninitialised
# signals before the first clock) are noise.
SIM_ARGS  += $(GENERICS) --ieee-asserts=disable-at-0

# Python packages: the test bench library, the tests of this run, the hdcref reference model.
export PYTHONPATH := $(SIM_DIR)/cocotb:$(TEST_DIR):$(REPO)/python$(if $(PYTHONPATH),:$(PYTHONPATH))
export HDC_SIMD HDC_CB HDC_AW HDC_SPM_NUM HDC_RTL HDC_PROTOCOL HDC_LAYOUT HDC_CASES HDC_SUITE HDC_PERF \
       HDC_FUZZ_ACTIONS HDC_LOCKSTEP_SELFTEST HDC_FU HDC_TRACE
export HDC_BUILD := $(BUILD)
export HDC_RUN_NAME := $(RUN_NAME)
export HDC_REPO := $(REPO)

include $(shell cocotb-config --makefiles)/Makefile.sim
