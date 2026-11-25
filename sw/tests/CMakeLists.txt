# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino

# Test helpers (hdc::testing), never installed.
add_library(hdc_testsupport STATIC
  support/fixtures.cpp
)
target_include_directories(hdc_testsupport PUBLIC ${CMAKE_CURRENT_SOURCE_DIR})
target_include_directories(hdc_testsupport SYSTEM PUBLIC ${PROJECT_SOURCE_DIR}/third_party)
target_link_libraries(hdc_testsupport PUBLIC hdc)
hdc_target_flags(hdc_testsupport)

add_executable(hdc_unit_tests
  main.cpp
  unit/test_smoke.cpp
  unit/test_basics.cpp
  unit/test_hypervector.cpp
  unit/test_ops.cpp
  unit/test_rng.cpp
)
target_link_libraries(hdc_unit_tests PRIVATE hdc_testsupport)
hdc_target_flags(hdc_unit_tests)

# hdc_add_suite(<suite>): one CTest test per doctest TEST_SUITE (plan D1).
function(hdc_add_suite suite)
  add_test(NAME unit.${suite} COMMAND hdc_unit_tests -ts=${suite})
endfunction()

hdc_add_suite(smoke)
hdc_add_suite(basics)
hdc_add_suite(hypervector)
hdc_add_suite(ops)
hdc_add_suite(rng)
