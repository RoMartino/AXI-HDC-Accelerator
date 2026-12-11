# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# cmake -DINFO=<hdc-info> -DA=<model> -DB=<model> -P compare_model_crc.cmake
# Fails unless the two models have the same payload CRC (same vectors, prototypes and counts).
foreach(m A B)
  execute_process(COMMAND ${INFO} --model ${${m}} OUTPUT_VARIABLE out RESULT_VARIABLE rc)
  if(NOT rc EQUAL 0)
    message(FATAL_ERROR "hdc-info --model ${${m}} failed (${rc})")
  endif()
  string(REGEX MATCH "payload_crc32=[0-9a-f]+" crc_${m} "${out}")
endforeach()
if(NOT crc_A OR NOT crc_A STREQUAL crc_B)
  message(FATAL_ERROR "different models: ${A} ${crc_A}, ${B} ${crc_B}")
endif()
message(STATUS "same payload: ${crc_A}")
