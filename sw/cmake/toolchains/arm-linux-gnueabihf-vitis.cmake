# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Cross build for the Zybo Z7-20 (Cortex-A9, Linux armhf) with the g++ 11.2 shipped with Vitis
# 2022.1. The sysroot has no static libc or libstdc++: the programs link dynamically against the
# board's glibc and libstdc++.so.6.0.29 (the same version as the sysroot).
#
#   cmake -S sw -B build/sw-cross -G Ninja \
#         -DCMAKE_TOOLCHAIN_FILE=cmake/toolchains/arm-linux-gnueabihf-vitis.cmake \
#         -DCMAKE_BUILD_TYPE=Release -DHDC_WARNINGS_AS_ERRORS=ON
#
# VITIS_ROOT (cache or environment) selects another Vitis installation.
set(CMAKE_SYSTEM_NAME Linux)
set(CMAKE_SYSTEM_PROCESSOR arm)

if(NOT VITIS_ROOT)
  if(DEFINED ENV{VITIS_ROOT})
    set(VITIS_ROOT "$ENV{VITIS_ROOT}")
  else()
    set(VITIS_ROOT "$ENV{HOME}/Programmi/Xilinx/Vitis/2022.1")
  endif()
endif()
set(VITIS_ROOT "${VITIS_ROOT}" CACHE PATH "Vitis installation with gnu/aarch32")
set(HDC_VITIS_GNU "${VITIS_ROOT}/gnu/aarch32/lin/gcc-arm-linux-gnueabi")
if(NOT EXISTS "${HDC_VITIS_GNU}/bin/arm-linux-gnueabihf-g++")
  message(FATAL_ERROR "no Vitis aarch32 g++ under ${HDC_VITIS_GNU} (set VITIS_ROOT)")
endif()

set(CMAKE_C_COMPILER "${HDC_VITIS_GNU}/bin/arm-linux-gnueabihf-gcc")
set(CMAKE_CXX_COMPILER "${HDC_VITIS_GNU}/bin/arm-linux-gnueabihf-g++")
set(CMAKE_SYSROOT "${HDC_VITIS_GNU}/cortexa9t2hf-neon-xilinx-linux-gnueabi")
# -Wno-psabi: g++ 11 notes the ABI change of GCC 7 for Span passed by value (informative only).
set(CMAKE_CXX_FLAGS_INIT "-mcpu=cortex-a9 -mfpu=neon -mfloat-abi=hard -Wno-psabi")
set(CMAKE_C_FLAGS_INIT "-mcpu=cortex-a9 -mfpu=neon -mfloat-abi=hard")

set(CMAKE_FIND_ROOT_PATH "${CMAKE_SYSROOT}")
set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)
