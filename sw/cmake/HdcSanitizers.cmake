# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# HDC_SANITIZE="address,undefined" instruments every target of the build (host only). -O1 as
# recommended for ASan: keeps the instrumented test suite (golden bulk cases) within its time budget.
# float-cast-overflow is added because GCC's "undefined" group does not include it.
if(HDC_SANITIZE)
  if(CMAKE_CROSSCOMPILING)
    message(FATAL_ERROR "HDC_SANITIZE is for host builds; the cross toolchain has no sanitizer runtime")
  endif()
  message(STATUS "hdc: sanitizers ${HDC_SANITIZE},float-cast-overflow")
  add_compile_options(-O1 -fsanitize=${HDC_SANITIZE},float-cast-overflow -fno-sanitize-recover=all
                      -fno-omit-frame-pointer)
  add_link_options(-fsanitize=${HDC_SANITIZE},float-cast-overflow)
endif()
