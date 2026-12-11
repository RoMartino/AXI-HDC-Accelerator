# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
cmake_minimum_required(VERSION 3.16...3.31)
project(hdc VERSION 2.0.0 DESCRIPTION "Software library for the AXI HDC accelerator" LANGUAGES CXX)

# The version constants of include/hdc/version.hpp must equal the project version.
file(STRINGS ${CMAKE_CURRENT_SOURCE_DIR}/include/hdc/version.hpp HDC_VERSION_LINES REGEX "kVersion(Major|Minor|Patch) = ")
string(REGEX REPLACE ".*kVersionMajor = ([0-9]+).*kVersionMinor = ([0-9]+).*kVersionPatch = ([0-9]+).*" "\\1.\\2.\\3"
       HDC_HEADER_VERSION "${HDC_VERSION_LINES}")
if(NOT HDC_HEADER_VERSION STREQUAL PROJECT_VERSION)
  message(FATAL_ERROR "include/hdc/version.hpp says ${HDC_HEADER_VERSION}, project() says ${PROJECT_VERSION}")
endif()

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

set(HDC_TOP_LEVEL OFF)
if(CMAKE_SOURCE_DIR STREQUAL PROJECT_SOURCE_DIR)
  set(HDC_TOP_LEVEL ON)
endif()
set(HDC_TESTS_DEFAULT OFF)
if(HDC_TOP_LEVEL AND NOT CMAKE_CROSSCOMPILING)
  set(HDC_TESTS_DEFAULT ON)
endif()

option(HDC_BUILD_TESTS "Build the unit tests" ${HDC_TESTS_DEFAULT})
option(HDC_BUILD_APPS "Build the hdc-* programs" ON)
option(HDC_BUILD_EXAMPLES "Build the examples" ON)
option(HDC_WITH_SIM "Build the simulated accelerator (hdc::sim)" ON)
option(HDC_WARNINGS_AS_ERRORS "Treat compiler warnings as errors" OFF)
option(HDC_CLANG_TIDY "Run clang-tidy on the library and the programs" OFF)
set(HDC_SANITIZE "" CACHE STRING "Sanitizers for host builds, e.g. address,undefined")
set(HDC_GOLDEN_VECTORS "AUTO" CACHE STRING "Golden-vector tests: AUTO, ON or OFF")
set_property(CACHE HDC_GOLDEN_VECTORS PROPERTY STRINGS AUTO ON OFF)
set(HDC_VECTORS_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../tests/vectors" CACHE PATH
    "Directory with the hdcvec golden vectors of hdcref")

# 64-bit off_t on 32-bit ARM for every target: mmap offsets above 2 GiB (L2C at 0xF8F02000) and the
# fake /dev/mem files of the tests. Makefile.native passes the same define.
add_compile_definitions(_FILE_OFFSET_BITS=64)

include(cmake/HdcCompilerFlags.cmake)
include(cmake/HdcSanitizers.cmake)

# --- library ------------------------------------------------------------------------------------
add_library(hdc
  src/accel_backend.cpp
  src/accelerator.cpp
  src/classifier.cpp
  src/crc32.cpp
  src/dataset.cpp
  src/encoder.cpp
  src/error.cpp
  src/hardware.cpp
  src/model_file.cpp
  src/hypervector.cpp
  src/isa.cpp
  src/ops.cpp
  src/ref_backend.cpp
  src/rng.cpp
  src/spm_layout.cpp
  src/version.cpp
  src/hw/barrier.cpp
  src/hw/clock.cpp
  src/hw/axi_dma.cpp
  src/hw/devmem_platform.cpp
  src/hw/memory.cpp
  src/hw/mmio_bus.cpp
  src/hw/register_bus.cpp
)
add_library(hdc::hdc ALIAS hdc)
target_include_directories(hdc PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
  $<INSTALL_INTERFACE:include>)
target_include_directories(hdc PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)
hdc_target_flags(hdc)
hdc_target_tidy(hdc)

# --- simulated accelerator and DMA (tests, programs with --sim) ------------------------------------
if((HDC_BUILD_TESTS OR HDC_BUILD_APPS OR HDC_BUILD_EXAMPLES) AND NOT HDC_WITH_SIM)
  message(STATUS "hdc: HDC_WITH_SIM=OFF ignored, the tests, programs and examples need hdc::sim (--sim)")
endif()
if(HDC_WITH_SIM OR HDC_BUILD_TESTS OR HDC_BUILD_APPS OR HDC_BUILD_EXAMPLES)
add_library(hdc_sim
  src/sim/sim_accelerator.cpp
  src/sim/sim_dma.cpp
  src/sim/sim_system.cpp
)
add_library(hdc::sim ALIAS hdc_sim)
target_link_libraries(hdc_sim PUBLIC hdc)
target_include_directories(hdc_sim PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)
hdc_target_flags(hdc_sim)
endif()

# --- programs (plan 6.5) -------------------------------------------------------------------------
if(HDC_BUILD_APPS)
  add_library(hdc_apps_common STATIC apps/common/cli.cpp apps/common/selftest.cpp)
  target_include_directories(hdc_apps_common PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/apps)
  target_link_libraries(hdc_apps_common PUBLIC hdc hdc_sim)
  hdc_target_flags(hdc_apps_common)
  hdc_target_tidy(hdc_apps_common)
  foreach(prog info selftest train predict bench)
    add_executable(hdc-${prog} apps/hdc_${prog}.cpp)
    target_link_libraries(hdc-${prog} PRIVATE hdc_apps_common)
    hdc_target_flags(hdc-${prog})
    hdc_target_tidy(hdc-${prog})
  endforeach()
endif()

# --- examples ------------------------------------------------------------------------------------
if(HDC_BUILD_EXAMPLES)
  add_executable(hdc-example-quickstart examples/quickstart.cpp)
  target_link_libraries(hdc-example-quickstart PRIVATE hdc hdc_sim)
  hdc_target_flags(hdc-example-quickstart)
endif()

# The release archives leave the tests out (.gitattributes, export-ignore): build without them.
if(HDC_BUILD_TESTS AND NOT EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/tests/CMakeLists.txt)
  message(STATUS "hdc: sw/tests is not in this source tree (release archive): tests not built")
  set(HDC_BUILD_TESTS OFF)
endif()
if(HDC_BUILD_TESTS)
  enable_testing()
  add_subdirectory(tests)
endif()
