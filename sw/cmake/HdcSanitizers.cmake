# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# HDC_SANITIZE="address,undefined" instruments every target of the build (host only). -O1 as
# recommended for ASan: keeps the instrumented test suite (golden bulk cases) within its time budget.
if(HDC_SANITIZE)
  message(STATUS "hdc: sanitizers ${HDC_SANITIZE}")
  add_compile_options(-O1 -fsanitize=${HDC_SANITIZE} -fno-sanitize-recover=all -fno-omit-frame-pointer)
  add_link_options(-fsanitize=${HDC_SANITIZE})
endif()
