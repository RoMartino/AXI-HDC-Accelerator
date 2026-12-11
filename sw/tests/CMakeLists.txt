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

# --- programs and example (plan 6.5): unit suites of the CLI and selftest engine, then the
# executables run by CTest on the simulator -----------------------------------------------------
if(TARGET hdc_apps_common)
  target_sources(hdc_unit_tests PRIVATE unit/test_cli.cpp unit/test_selftest.cpp)
  target_link_libraries(hdc_unit_tests PRIVATE hdc_apps_common)
  hdc_add_suite(cli)
  hdc_add_suite(selftest)

  set(HDC_TINY ${CMAKE_CURRENT_SOURCE_DIR}/data)
  set(HDC_IRIS ${PROJECT_SOURCE_DIR}/../datasets/iris)
  set(HDC_OUT ${CMAKE_CURRENT_BINARY_DIR}/app-out)
  file(MAKE_DIRECTORY ${HDC_OUT})
  file(WRITE ${HDC_OUT}/one_based.csv "# features=2 classes=2\n1,0.5,0.5\n2,0.25,0.75\n")

  foreach(prog info selftest train predict bench)
    add_test(NAME app.help_${prog} COMMAND hdc-${prog} --help)
  endforeach()
  add_test(NAME app.info_sim COMMAND hdc-info --sim)
  set_tests_properties(app.info_sim PROPERTIES PASS_REGULAR_EXPRESSION "SIMD=16 SPM_NUM=4")
  add_test(NAME app.info_sim_config_mismatch COMMAND hdc-info --sim=8,4,16,16 --expect-simd 16)
  set_tests_properties(app.info_sim_config_mismatch PROPERTIES
                       PASS_REGULAR_EXPRESSION "ConfigMismatch.*SIMD=8, expected 16")
  add_test(NAME app.info_layout_isolet COMMAND hdc-info --sim --layout 617,10,26)
  set_tests_properties(app.info_layout_isolet PROPERTIES PASS_REGULAR_EXPRESSION "base_vectors")
  add_test(NAME app.selftest_sim COMMAND hdc-selftest --sim --cases 30 --stress 100 --json)
  set_tests_properties(app.selftest_sim PROPERTIES
                       PASS_REGULAR_EXPRESSION "\"summary\":true[^\n]*\"failures\":0")
  add_test(NAME app.selftest_sim_simd4_cb8 COMMAND hdc-selftest --sim=4,4,8,16 --cases 20 --stress 50)
  add_test(NAME app.selftest_sim_simd32_aw20 COMMAND hdc-selftest --sim=32,4,16,20 --cases 20 --stress 50)
  add_test(NAME app.bench_sim_smoke COMMAND hdc-bench --sim --iterations 20 --json)
  set_tests_properties(app.bench_sim_smoke PROPERTIES PASS_REGULAR_EXPRESSION "\"op\":\"bind\"")

  add_test(NAME app.train_ref COMMAND hdc-train --train ${HDC_TINY}/tiny_train.csv
                                      --model ${HDC_OUT}/tiny_ref.hdcm)
  add_test(NAME app.train_compare_backends_sim
           COMMAND hdc-train --sim --compare-backends --train ${HDC_TINY}/tiny_train.csv
                   --model ${HDC_OUT}/tiny_sim.hdcm)
  add_test(NAME app.train_cb8_ref COMMAND hdc-train --counter-bits 8 --train ${HDC_TINY}/tiny_train.csv
                                          --model ${HDC_OUT}/tiny_cb8.hdcm)
  set_tests_properties(app.train_ref PROPERTIES FIXTURES_SETUP tiny_ref)
  set_tests_properties(app.train_compare_backends_sim PROPERTIES FIXTURES_SETUP tiny_sim
                       PASS_REGULAR_EXPRESSION "compare-backends: identical")
  set_tests_properties(app.train_cb8_ref PROPERTIES FIXTURES_SETUP tiny_cb8)
  add_test(NAME app.predict_ref COMMAND hdc-predict --model ${HDC_OUT}/tiny_ref.hdcm --distances
                                        --test ${HDC_TINY}/tiny_test.csv --output ${HDC_OUT}/pred_ref.csv)
  set_tests_properties(app.predict_ref PROPERTIES FIXTURES_REQUIRED tiny_ref FIXTURES_SETUP pred_ref
                       PASS_REGULAR_EXPRESSION "accuracy")
  add_test(NAME app.predict_compare_backends_sim
           COMMAND hdc-predict --sim --compare-backends --model ${HDC_OUT}/tiny_sim.hdcm
                   --test ${HDC_TINY}/tiny_test.csv --output ${HDC_OUT}/pred_sim.csv)
  set_tests_properties(app.predict_compare_backends_sim PROPERTIES FIXTURES_REQUIRED tiny_sim
                       FIXTURES_SETUP pred_sim PASS_REGULAR_EXPRESSION "compare-backends: identical")
  add_test(NAME app.predict_output_identical_ref_vs_sim
           COMMAND ${CMAKE_COMMAND} -E compare_files ${HDC_OUT}/pred_ref.csv ${HDC_OUT}/pred_sim.csv)
  set_tests_properties(app.predict_output_identical_ref_vs_sim PROPERTIES
                       FIXTURES_REQUIRED "pred_ref;pred_sim")
  add_test(NAME app.models_identical_ref_vs_sim
           COMMAND ${CMAKE_COMMAND} -DINFO=$<TARGET_FILE:hdc-info> -DA=${HDC_OUT}/tiny_ref.hdcm
                   -DB=${HDC_OUT}/tiny_sim.hdcm -P ${PROJECT_SOURCE_DIR}/cmake/compare_model_crc.cmake)
  set_tests_properties(app.models_identical_ref_vs_sim PROPERTIES FIXTURES_REQUIRED "tiny_ref;tiny_sim")
  add_test(NAME app.predict_rejects_other_config_model
           COMMAND hdc-predict --sim --model ${HDC_OUT}/tiny_cb8.hdcm --test ${HDC_TINY}/tiny_test.csv)
  set_tests_properties(app.predict_rejects_other_config_model PROPERTIES FIXTURES_REQUIRED tiny_cb8
                       PASS_REGULAR_EXPRESSION "ModelMismatch.*COUNTER_BITS=16")
  add_test(NAME app.train_rejects_one_based_labels
           COMMAND hdc-train --train ${HDC_OUT}/one_based.csv --model ${HDC_OUT}/never.hdcm)
  set_tests_properties(app.train_rejects_one_based_labels PROPERTIES
                       PASS_REGULAR_EXPRESSION "FileFormat.*0-based")
  if(EXISTS ${HDC_IRIS}/train.csv)
    # the board flow of the Linux campaign: D 1024, seed 20261203 -> 90.0 % as hdcref
    add_test(NAME app.iris_train_sim
             COMMAND hdc-train --sim --seed 20261203 --train ${HDC_IRIS}/train.csv
                     --model ${HDC_OUT}/iris_sim.hdcm)
    set_tests_properties(app.iris_train_sim PROPERTIES FIXTURES_SETUP iris_sim)
    add_test(NAME app.iris_predict_sim_90_percent
             COMMAND hdc-predict --sim --model ${HDC_OUT}/iris_sim.hdcm --test ${HDC_IRIS}/test.csv)
    set_tests_properties(app.iris_predict_sim_90_percent PROPERTIES FIXTURES_REQUIRED iris_sim
                         PASS_REGULAR_EXPRESSION "accuracy 90.0 % \\(27/30\\)")
  endif()
endif()
if(TARGET hdc-example-quickstart AND EXISTS ${PROJECT_SOURCE_DIR}/../datasets/iris/train.csv)
  add_test(NAME example.quickstart_sim
           COMMAND hdc-example-quickstart --sim ${PROJECT_SOURCE_DIR}/../datasets/iris)
  set_tests_properties(example.quickstart_sim PROPERTIES PASS_REGULAR_EXPRESSION
                       "= hdc::ref::bind.*accuratezza 90 % \\(27/30\\)")
endif()
