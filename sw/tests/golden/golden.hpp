// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Registry of the golden-vector handlers: one per hdcvec op (python/hdcref/hdcvec.py SCHEMA).
#ifndef HDC_TESTS_GOLDEN_GOLDEN_HPP
#define HDC_TESTS_GOLDEN_GOLDEN_HPP

#include <cstdint>
#include <functional>
#include <map>
#include <set>
#include <string>
#include <vector>

#include "hdc/crc32.hpp"
#include "hdc/hypervector.hpp"
#include "support/hdcvec.hpp"

namespace hdc::testing {

struct GoldenHandler {
  /// Compares a plain case; returns "" on a match, otherwise what differs.
  std::function<std::string(const HdcvecFile&, const HdcvecCase&)> plain;
  /// Regenerates a bulk case (bulk=1 seed count d) and returns the CRC-32 of its outputs.
  std::function<std::uint32_t(const HdcvecFile&, const HdcvecCase&)> bulk;
};

/// Registers the handler of `op` (used from static initialisers of the golden_*.cpp files).
bool register_golden(const std::string& op, GoldenHandler handler);
const GoldenHandler* golden_handler(const std::string& op);
/// Ops whose handlers belong to plan tasks not implemented yet.
std::set<std::string> golden_deferred_ops();

/// Cases of one op found in the vector files.
struct GoldenCounts {
  std::size_t handmade = 0;        ///< in tests/data/handmade_v2.hdcvec
  std::size_t external_plain = 0;  ///< in the hdcref files of HDC_VECTORS_DIR
  std::size_t external_bulk = 0;
};
/// Coverage required of an op: with `required` (HDC_GOLDEN_VECTORS=ON) or when vector files are
/// present, the hdcref files must have cases of the op and, for an op with a bulk form, bulk cases;
/// in AUTO without vector files nothing is required. Returns the problems (empty = fine).
std::vector<std::string> golden_coverage_problems(const std::string& op, const GoldenCounts& counts,
                                                  bool required, bool have_external_files);

/// Every vector file: the hand-made one first, then the hdcref files (parsed once). The directory
/// is HDC_VECTORS_DIR, overridden at run time by the environment variable of the same name.
const std::vector<HdcvecFile>& golden_files();
std::string golden_vectors_dir();
bool golden_required();
std::size_t golden_external_files();
/// Runs every v2 case of `op` and reports mismatches with file, line and case id.
void run_golden(const std::string& op);

// --- helpers shared by the handlers ------------------------------------------------------------

/// Input or output word list `name` of a case ("" in `missing` if absent).
const std::vector<std::uint32_t>& words_of(
    const HdcvecCase& c, const std::map<std::string, std::vector<std::uint32_t>>& m,
    const std::string& name);
/// `count` consecutive hypervectors of dimension `dim` stored back to back in `words`.
std::vector<Hypervector> hvs_of(const std::vector<std::uint32_t>& words, std::uint32_t dim,
                                std::size_t count);
/// "" if equal, otherwise "<name>: word <i> 0x.. != 0x.." (or a size mismatch).
std::string compare_words(const std::string& name, Span<const std::uint32_t> got,
                          const std::vector<std::uint32_t>& want);
std::string compare_int(const std::string& name, std::uint64_t got, std::uint64_t want);
/// CRC-32 continuation over words (4 bytes little-endian each) and over a 32-bit integer.
std::uint32_t crc_words(std::uint32_t crc, Span<const std::uint32_t> words);
std::uint32_t crc_u32(std::uint32_t crc, std::uint32_t value);

}  // namespace hdc::testing

#endif
