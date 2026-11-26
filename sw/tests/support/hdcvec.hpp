// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Reader of the hdcvec golden-vector format, version 1 (contract K3). The grammar is the one of
// python/hdcref/hdcvec.py, which is normative; this parser follows it rule by rule.
#ifndef HDC_TESTS_SUPPORT_HDCVEC_HPP
#define HDC_TESTS_SUPPORT_HDCVEC_HPP

#include <cstdint>
#include <map>
#include <string>
#include <string_view>
#include <vector>

namespace hdc::testing {

struct HdcvecConfig {
  std::uint32_t d = 0, simd = 0, cb = 0;
  std::string layout;
  std::uint64_t seed = 0;
};

struct HdcvecCase {
  std::string id, op;
  std::size_t line = 0;                         ///< line of the 'case' entry
  std::map<std::string, std::uint64_t> params;  ///< k, n, classes, bulk, seed, count, d
  std::map<std::string, std::vector<std::uint32_t>> in, out;
  std::map<std::string, std::uint64_t> out_int;  ///< 'out <name> int <decimal>'
};

struct HdcvecFile {
  int version = 0;
  HdcvecConfig config;
  std::vector<HdcvecCase> cases;
  std::string path;
};

/// Parses the text of a vector file; errors are hdc::Error (FileFormat) "<source>:<line>: ...".
HdcvecFile parse_hdcvec(std::string_view text, const std::string& source);
/// Reads and parses a vector file.
HdcvecFile read_hdcvec(const std::string& path);
/// The *.hdcvec files of `dir`, sorted; empty if `dir` does not exist.
std::vector<std::string> list_hdcvec(const std::string& dir);
/// Decodes the float64 encoding of hdcvec (IEEE-754 bit pattern, low word first).
double word_pair_to_double(std::uint32_t lo, std::uint32_t hi);

}  // namespace hdc::testing

#endif
