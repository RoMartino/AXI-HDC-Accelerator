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

/// Every vector file: the hand-made one first, then HDC_VECTORS_DIR (parsed once).
const std::vector<HdcvecFile>& golden_files();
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
