# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# HDC_SANITIZE="address,undefined" instruments every target of the build (host only).
if(HDC_SANITIZE)
  message(STATUS "hdc: sanitizers ${HDC_SANITIZE}")
  add_compile_options(-fsanitize=${HDC_SANITIZE} -fno-sanitize-recover=all -fno-omit-frame-pointer)
  add_link_options(-fsanitize=${HDC_SANITIZE})
endif()
