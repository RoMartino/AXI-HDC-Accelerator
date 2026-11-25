# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino

add_executable(hdc_unit_tests
  main.cpp
  unit/test_smoke.cpp
)
target_include_directories(hdc_unit_tests SYSTEM PRIVATE ${PROJECT_SOURCE_DIR}/third_party)
hdc_target_flags(hdc_unit_tests)

# hdc_add_suite(<suite>): one CTest test per doctest TEST_SUITE (plan D1).
function(hdc_add_suite suite)
  add_test(NAME unit.${suite} COMMAND hdc_unit_tests -ts=${suite})
endfunction()

hdc_add_suite(smoke)
