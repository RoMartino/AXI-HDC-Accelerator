# V1 hardware diagnostics for the deployed V9 bitstream.
#
#   make cross     cross-build on the host with the Vitis 2022.1 toolchain
#   make native    build on the board (g++ 11.2 of the PetaLinux rootfs)
#   make test      host unit tests + all diagnostics against the behavioural model
#   make clean
#
# CROSS_COMPILE selects the compiler prefix (empty = native g++). The output
# goes to build/<cross|native>/bin/<diagnostic>.

SHELL := /bin/sh

VITIS ?= /home/rocco/Programmi/Xilinx/Vitis/2022.1
VITIS_CROSS ?= $(VITIS)/gnu/aarch32/lin/gcc-arm-linux-gnueabi/bin/arm-linux-gnueabihf-
CROSS_COMPILE ?=

CXX := $(CROSS_COMPILE)g++
VERSION ?= $(shell git describe --always --dirty 2>/dev/null || echo unknown)
CXXFLAGS ?= -O2 -g
WARNFLAGS := -Wall -Wextra
override CXXFLAGS += -std=c++11 $(WARNFLAGS) -DV1DIAG_VERSION='"$(VERSION)"'
LDFLAGS ?=

ifeq ($(strip $(CROSS_COMPILE)),)
BUILD ?= build/native
else
BUILD ?= build/cross
endif

DIAGS := a_clock b_pi_bundle_clip c_sim_rd_eq_rs1 d_search_state \
         e_memld_prefill f_memstr_backpressure g_back_to_back h_baseline

# registry function of each diagnostic (src/diag/diags.hpp)
info_a_clock := diag_a_clock
info_b_pi_bundle_clip := diag_b_pi
info_c_sim_rd_eq_rs1 := diag_c_sim_rd_rs1
info_d_search_state := diag_d_search_state
info_e_memld_prefill := diag_e_memld_prefill
info_f_memstr_backpressure := diag_f_memstr_backpressure
info_g_back_to_back := diag_g_back_to_back
info_h_baseline := diag_h_baseline

COMMON_SRC := $(wildcard src/common/*.cpp)
DIAG_SRC := src/diag/helpers.cpp $(foreach d,$(DIAGS),$(wildcard src/diag/$(d).cpp))
LIB_OBJ := $(patsubst src/%.cpp,$(BUILD)/obj/%.o,$(COMMON_SRC) $(DIAG_SRC))
BINS := $(addprefix $(BUILD)/bin/,$(DIAGS))

.PHONY: all cross native test clean help check-sources

all: $(BINS)
	@echo "built $(words $(BINS)) diagnostics in $(BUILD)/bin ($(CXX))"

cross:
	@test -x "$(VITIS_CROSS)g++" || { echo "cross compiler not found: $(VITIS_CROSS)g++" >&2; exit 1; }
	$(MAKE) CROSS_COMPILE="$(VITIS_CROSS)" all

native:
	$(MAKE) CROSS_COMPILE= all

$(BUILD)/obj/%.o: src/%.cpp
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -c $< -o $@

$(BUILD)/obj/main_%.o: src/diag/main.cpp
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -DDIAG_INFO=$(info_$*) -c $< -o $@

$(BUILD)/bin/%: $(BUILD)/obj/main_%.o $(LIB_OBJ)
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) $^ $(LDFLAGS) -o $@

# ------------------------------------------------------------- host tests ----
TEST_BUILD := build/host-test
TEST_LIB_OBJ := $(patsubst src/%.cpp,$(TEST_BUILD)/obj/%.o,$(COMMON_SRC) $(DIAG_SRC))

$(TEST_BUILD)/obj/%.o: src/%.cpp
	@mkdir -p $(dir $@)
	g++ $(CXXFLAGS) -Werror -MMD -MP -c $< -o $@

$(TEST_BUILD)/test_ref: $(TEST_BUILD)/obj/tests/test_ref.o $(TEST_LIB_OBJ)
	g++ $(CXXFLAGS) $^ -o $@

$(TEST_BUILD)/test_sim: $(TEST_BUILD)/obj/tests/test_sim.o $(TEST_LIB_OBJ)
	g++ $(CXXFLAGS) $^ -o $@

test: $(TEST_BUILD)/test_ref $(TEST_BUILD)/test_sim
	$(TEST_BUILD)/test_ref
	$(TEST_BUILD)/test_sim
	bash src/tests/run_all_selftest.sh
	bash src/tests/collect_selftest.sh

clean:
	rm -rf build

help:
	@sed -n '2,10p' Makefile

-include $(shell find build -name '*.d' 2>/dev/null)
