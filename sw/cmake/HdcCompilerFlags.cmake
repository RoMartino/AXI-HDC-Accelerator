# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
#
# Warning set and code-generation flags shared by every target of sw/ (plan D12).

set(HDC_WARNING_FLAGS
    -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Wsign-conversion -Wold-style-cast
    -Wnon-virtual-dtor -Woverloaded-virtual -Wcast-align)

# hdc_target_flags(<target>): warnings, -Werror when HDC_WARNINGS_AS_ERRORS, and no FP contraction
# (bit-exact quantisation across host and board, plan D11).
function(hdc_target_flags target)
  target_compile_options(${target} PRIVATE ${HDC_WARNING_FLAGS} -ffp-contract=off)
  if(HDC_WARNINGS_AS_ERRORS)
    target_compile_options(${target} PRIVATE -Werror)
  endif()
endfunction()

# hdc_target_tidy(<target>): run clang-tidy on the target when HDC_CLANG_TIDY (plan D15: only the
# library and the programs, never the tests or third-party code).
function(hdc_target_tidy target)
  if(HDC_CLANG_TIDY)
    find_program(HDC_CLANG_TIDY_EXE NAMES clang-tidy)
    if(NOT HDC_CLANG_TIDY_EXE)
      message(FATAL_ERROR "HDC_CLANG_TIDY=ON but clang-tidy was not found (pip3 install --user -r sw/requirements-tools.txt)")
    endif()
    set_target_properties(${target} PROPERTIES CXX_CLANG_TIDY "${HDC_CLANG_TIDY_EXE}")
  endif()
endfunction()
