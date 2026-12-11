# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino

# Test helpers (hdc::testing), never installed.
add_library(hdc_testsupport STATIC
  support/fixtures.cpp
  support/hdcvec.cpp
  support/layout_checker.cpp
  support/sim_fixtures.cpp
)
target_include_directories(hdc_testsupport PUBLIC ${CMAKE_CURRENT_SOURCE_DIR})
target_include_directories(hdc_testsupport SYSTEM PUBLIC ${PROJECT_SOURCE_DIR}/third_party)
target_link_libraries(hdc_testsupport PUBLIC hdc hdc_sim)
hdc_target_flags(hdc_testsupport)

add_executable(hdc_unit_tests
  main.cpp
  unit/test_smoke.cpp
  unit/test_basics.cpp
  unit/test_hypervector.cpp
  unit/test_ops.cpp
  unit/test_rng.cpp
  unit/test_hdcvec.cpp
  unit/test_register_bus.cpp
  unit/test_memory_clock.cpp
  unit/test_mmio.cpp
  unit/test_axi_dma.cpp
  unit/test_spm_layout.cpp
  unit/test_encoder.cpp
  unit/test_model_file.cpp
  unit/test_dataset.cpp
  unit/test_classifier.cpp
  unit/test_regmap.cpp
  unit/test_isa.cpp
  unit/test_sim_accelerator.cpp
  unit/test_accelerator_open.cpp
  unit/test_accelerator_transfer.cpp
  unit/test_accelerator_ops.cpp
  unit/test_accelerator_random.cpp
  unit/test_accel_backend.cpp
  golden/test_golden.cpp
  golden/golden_ops.cpp
  golden/golden_encoder.cpp
  golden/golden_classifier.cpp
)
target_link_libraries(hdc_unit_tests PRIVATE hdc_testsupport hdc_sim)
hdc_target_flags(hdc_unit_tests)

# Golden vectors (plan 6.1.5): AUTO uses HDC_VECTORS_DIR when it holds *.hdcvec files, ON requires
# them, OFF does not register the golden suite.
string(TOUPPER "${HDC_GOLDEN_VECTORS}" HDC_GOLDEN_MODE)
set(HDC_GOLDEN_REQUIRED 0)
if(HDC_GOLDEN_MODE STREQUAL "ON")
  set(HDC_GOLDEN_REQUIRED 1)
endif()
target_compile_definitions(hdc_unit_tests PRIVATE
  HDC_PROJECT_VERSION="${PROJECT_VERSION}"
  HDC_VECTORS_DIR="${HDC_VECTORS_DIR}"
  HDC_GOLDEN_REQUIRED=${HDC_GOLDEN_REQUIRED})
target_compile_definitions(hdc_testsupport PUBLIC HDC_TEST_DATA_DIR="${CMAKE_CURRENT_SOURCE_DIR}/data")

# hdc_add_suite(<suite>): one CTest test per doctest TEST_SUITE (plan D1).
function(hdc_add_suite suite)
  add_test(NAME unit.${suite} COMMAND hdc_unit_tests -ts=${suite})
endfunction()

hdc_add_suite(smoke)
hdc_add_suite(basics)
hdc_add_suite(hypervector)
hdc_add_suite(ops)
hdc_add_suite(rng)
hdc_add_suite(hdcvec)
hdc_add_suite(golden_rules)
hdc_add_suite(register_bus)
hdc_add_suite(memory_clock)
hdc_add_suite(mmio)
hdc_add_suite(axi_dma)
hdc_add_suite(spm_layout)
hdc_add_suite(encoder)
hdc_add_suite(model_file)
hdc_add_suite(dataset)
hdc_add_suite(classifier)
hdc_add_suite(regmap)
hdc_add_suite(isa)
hdc_add_suite(sim_accelerator)
hdc_add_suite(accelerator_open)
hdc_add_suite(accelerator_transfer)
hdc_add_suite(accelerator_ops)
hdc_add_suite(accelerator_random)
hdc_add_suite(accel_backend)
if(NOT HDC_GOLDEN_MODE STREQUAL "OFF")
  hdc_add_suite(golden)
endif()
# AUTO mode without hdcref vectors (e.g. a board build without tests/vectors): must pass on the
# hand-made file alone.
file(MAKE_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}/no-vectors)
add_test(NAME unit.golden_auto_without_vectors COMMAND hdc_unit_tests -ts=golden)
set_tests_properties(unit.golden_auto_without_vectors PROPERTIES
  ENVIRONMENT "HDC_VECTORS_DIR=${CMAKE_CURRENT_BINARY_DIR}/no-vectors;HDC_GOLDEN_REQUIRED=0")

# Generated files must match their sources: needs a python3 with PyYAML and numpy (the repository's
# Python tools); skipped without one.
find_program(HDC_PYTHON3 NAMES python3)
set(HDC_PYTHON3_OK FALSE)
if(HDC_PYTHON3)
  execute_process(COMMAND ${HDC_PYTHON3} -c "import yaml, numpy" RESULT_VARIABLE _hdc_py_rc
                  OUTPUT_QUIET ERROR_QUIET)
  if(_hdc_py_rc EQUAL 0)
    set(HDC_PYTHON3_OK TRUE)
  endif()
endif()
if(HDC_PYTHON3_OK)
  add_test(NAME lint.regmap_up_to_date
           COMMAND ${HDC_PYTHON3} ${PROJECT_SOURCE_DIR}/../scripts/gen_regmap.py --check)
  add_test(NAME lint.isa_cases_up_to_date
           COMMAND ${HDC_PYTHON3} ${CMAKE_CURRENT_SOURCE_DIR}/tools/gen_isa_cases.py --check)
else()
  message(STATUS "hdc: no python3 with yaml and numpy, lint.regmap/isa_cases_up_to_date skipped")
endif()
