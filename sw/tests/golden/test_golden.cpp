// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Golden-vector tests: the C++ library against hdcref (contract K3, python/hdcref/hdcvec.py).
// Plain cases compare every output; bulk cases regenerate their inputs exactly as
// python/hdcref/vectors.py ("Bulk cases") and compare the CRC-32 of the outputs.
#include <doctest/doctest.h>

#include <cstdint>
#include <cstdlib>
#include <functional>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <vector>

#include "golden/golden.hpp"
#include "hdc/error.hpp"
#include "support/fixtures.hpp"

namespace hdc::testing {

namespace {

std::map<std::string, GoldenHandler>& registry() {
  static std::map<std::string, GoldenHandler> handlers;
  return handlers;
}

}  // namespace

bool register_golden(const std::string& op, GoldenHandler handler) {
  registry()[op] = std::move(handler);
  return true;
}

const GoldenHandler* golden_handler(const std::string& op) {
  const auto it = registry().find(op);
  return it == registry().end() ? nullptr : &it->second;
}

std::vector<std::string> golden_coverage_problems(const std::string& op, const GoldenCounts& counts,
                                                  bool required, bool have_external_files) {
  static const std::set<std::string> kBulkOps = {"bind", "bundle", "clip",  "permute",
                                                 "sim",  "search", "encode"};
  std::vector<std::string> problems;
  if (!required && !have_external_files)
    return problems;  // AUTO without hdcref files: hand-made only
  if (counts.external_plain + counts.external_bulk == 0) {
    problems.push_back(op + ": no cases in the hdcref vector files");
  } else if (kBulkOps.count(op) != 0 && counts.external_bulk == 0) {
    problems.push_back(op + ": no bulk cases in the hdcref vector files");
  }
  return problems;
}

std::set<std::string> golden_deferred_ops() { return {}; }

const std::vector<std::uint32_t>& words_of(
    const HdcvecCase& c, const std::map<std::string, std::vector<std::uint32_t>>& m,
    const std::string& name) {
  const auto it = m.find(name);
  if (it == m.end()) {
    throw hdc::Error(hdc::Errc::FileFormat, "case " + c.id + ": missing '" + name + "'");
  }
  return it->second;
}

std::vector<Hypervector> hvs_of(const std::vector<std::uint32_t>& words, std::uint32_t dim,
                                std::size_t count) {
  const std::size_t per = dim / 32;
  if (words.size() != per * count) {
    throw hdc::Error(hdc::Errc::FileFormat, std::to_string(words.size()) + " words for " +
                                                std::to_string(count) + " vectors of " +
                                                std::to_string(dim) + " bits");
  }
  std::vector<Hypervector> out;
  for (std::size_t i = 0; i < count; ++i) {
    out.push_back(Hypervector::from_words(
        dim,
        std::vector<std::uint32_t>(words.begin() + static_cast<std::ptrdiff_t>(i * per),
                                   words.begin() + static_cast<std::ptrdiff_t>((i + 1) * per))));
  }
  return out;
}

std::string compare_words(const std::string& name, Span<const std::uint32_t> got,
                          const std::vector<std::uint32_t>& want) {
  if (got.size() != want.size()) {
    return name + ": " + std::to_string(got.size()) + " words, expected " +
           std::to_string(want.size()) + "; ";
  }
  for (std::size_t i = 0; i < want.size(); ++i) {
    if (got[i] != want[i]) {
      std::ostringstream os;
      os << name << ": word " << i << " 0x" << std::hex << got[i] << " != 0x" << want[i] << "; ";
      return os.str();
    }
  }
  return "";
}

std::string compare_int(const std::string& name, std::uint64_t got, std::uint64_t want) {
  if (got == want) return "";
  return name + ": " + std::to_string(got) + " != " + std::to_string(want) + "; ";
}

std::uint32_t crc_words(std::uint32_t crc, Span<const std::uint32_t> words) {
  std::vector<std::uint8_t> bytes(words.size() * 4);
  for (std::size_t i = 0; i < words.size(); ++i) {
    for (std::size_t b = 0; b < 4; ++b) {
      bytes[4 * i + b] = static_cast<std::uint8_t>(words[i] >> (8 * b));
    }
  }
  return hdc::crc32(bytes, crc);
}

std::uint32_t crc_u32(std::uint32_t crc, std::uint32_t value) {
  const std::uint32_t one[1] = {value};
  return crc_words(crc, Span<const std::uint32_t>(one, 1));
}

// HDC_VECTORS_DIR and HDC_GOLDEN_REQUIRED from the environment override the build settings
// (CTest runs the suite once more in AUTO mode on an empty directory).
std::string golden_vectors_dir() {
  const char* env = std::getenv("HDC_VECTORS_DIR");
  return env != nullptr ? std::string(env) : std::string(HDC_VECTORS_DIR);
}

bool golden_required() {
  const char* env = std::getenv("HDC_GOLDEN_REQUIRED");
  return env != nullptr ? std::string(env) == "1" : HDC_GOLDEN_REQUIRED != 0;
}

const std::vector<HdcvecFile>& golden_files() {
  static const std::vector<HdcvecFile> files = [] {
    std::vector<HdcvecFile> out;
    out.push_back(read_hdcvec(std::string(HDC_TEST_DATA_DIR) + "/handmade_v2.hdcvec"));
    for (const std::string& path : list_hdcvec(golden_vectors_dir()))
      out.push_back(read_hdcvec(path));
    return out;
  }();
  return files;
}

std::size_t golden_external_files() { return golden_files().size() - 1; }

void run_golden(const std::string& op) {
  const auto it = registry().find(op);
  REQUIRE_MESSAGE(it != registry().end(), "no golden handler for op ", op);
  GoldenCounts counts;
  std::vector<std::string> failures;
  const std::vector<HdcvecFile>& files = golden_files();
  for (std::size_t fi = 0; fi < files.size(); ++fi) {
    const HdcvecFile& file = files[fi];
    if (file.config.layout != "v2") continue;
    for (const HdcvecCase& c : file.cases) {
      if (c.op != op) continue;
      const bool is_bulk = c.params.count("bulk") != 0;
      std::string message;
      if (is_bulk) {
        if (!it->second.bulk) {
          message = "bulk form not handled";
        } else {
          const std::uint32_t crc = it->second.bulk(file, c);
          const std::uint64_t want = c.out_int.at("crc32");
          if (crc != want) {
            std::ostringstream os;
            os << "crc32 " << crc << " != " << want;
            message = os.str();
          }
        }
      } else {
        message = it->second.plain(file, c);
      }
      if (fi == 0) {
        ++counts.handmade;
      } else {
        ++(is_bulk ? counts.external_bulk : counts.external_plain);
      }
      if (!message.empty()) {
        failures.push_back(file.path + ":" + std::to_string(c.line) + ": case " + c.id + ": " +
                           message);
      }
    }
  }
  INFO(op, ": ", counts.handmade, " hand-made, ", counts.external_plain, " plain and ",
       counts.external_bulk, " bulk cases from hdcref");
  for (const std::string& p :
       golden_coverage_problems(op, counts, golden_required(), golden_external_files() > 0)) {
    FAIL_CHECK(p);
  }
  if (golden_external_files() == 0 && counts.handmade == 0) {
    MESSAGE(op, ": no vector files in ", golden_vectors_dir(), " (AUTO): skipped");
  }
  for (std::size_t i = 0; i < failures.size() && i < 10; ++i) FAIL_CHECK(failures[i]);
  CHECK(failures.empty());
}

}  // namespace hdc::testing

using hdc::testing::golden_external_files;
using hdc::testing::golden_files;

TEST_SUITE("golden_rules") {
  TEST_CASE("golden_coverage_auto_without_vector_files_skips") {
    const hdc::testing::GoldenCounts none{};
    CHECK(hdc::testing::golden_coverage_problems("rng", none, false, false).empty());
    CHECK(hdc::testing::golden_coverage_problems("bind", none, false, false).empty());
  }

  TEST_CASE("golden_coverage_requires_external_cases") {
    hdc::testing::GoldenCounts handmade_only{};
    handmade_only.handmade = 5;
    // ON mode, or AUTO with vector files present: hand-made cases are not enough
    CHECK_FALSE(hdc::testing::golden_coverage_problems("rng", handmade_only, true, false).empty());
    CHECK_FALSE(hdc::testing::golden_coverage_problems("rng", handmade_only, false, true).empty());
  }

  TEST_CASE("golden_coverage_requires_bulk_cases_for_bulk_ops") {
    hdc::testing::GoldenCounts plain_only{};
    plain_only.external_plain = 50;
    const auto bind = hdc::testing::golden_coverage_problems("bind", plain_only, true, true);
    REQUIRE(bind.size() == 1);
    CHECK(hdc::testing::contains(bind[0], "bulk"));
    CHECK(hdc::testing::golden_coverage_problems("rng", plain_only, true, true)
              .empty());  // no bulk form
    hdc::testing::GoldenCounts both = plain_only;
    both.external_bulk = 2;
    CHECK(hdc::testing::golden_coverage_problems("encode", both, true, true).empty());
  }
}

TEST_SUITE("golden") {
  TEST_CASE("golden_vectors_present_when_required") {
    INFO("hdcref vector files: ", golden_external_files(), " in ",
         hdc::testing::golden_vectors_dir());
    if (hdc::testing::golden_required()) CHECK(golden_external_files() > 0);
  }

  TEST_CASE("golden_v2_covers_every_file") {
    // Ops whose handlers come with later tasks of the plan: none since 6.4.5.
    const std::set<std::string> deferred = hdc::testing::golden_deferred_ops();
    std::size_t v1_files = 0, handled = 0, deferred_cases = 0;
    for (const auto& file : golden_files()) {
      if (file.config.layout != "v2") {
        ++v1_files;
        continue;
      }
      for (const auto& c : file.cases) {
        const bool bulk = c.params.count("bulk") != 0;
        const auto* h = hdc::testing::golden_handler(c.op);
        if (deferred.count(c.op) != 0) {
          ++deferred_cases;
        } else if (h == nullptr || (bulk && !h->bulk)) {
          FAIL_CHECK(file.path << ": case " << c.id << ": op " << c.op << (bulk ? " (bulk)" : "")
                               << " has no golden handler");
        } else {
          ++handled;
        }
      }
    }
    INFO("v2 cases handled: ", handled, ", deferred to later tasks: ", deferred_cases,
         ", v1 files skipped: ", v1_files);
    CHECK(handled > 0);
  }

  TEST_CASE("golden_v2_bind") { hdc::testing::run_golden("bind"); }
  TEST_CASE("golden_v2_bundle") { hdc::testing::run_golden("bundle"); }
  TEST_CASE("golden_v2_clip") { hdc::testing::run_golden("clip"); }
  TEST_CASE("golden_v2_permute") { hdc::testing::run_golden("permute"); }
  TEST_CASE("golden_v2_sim") { hdc::testing::run_golden("sim"); }
  TEST_CASE("golden_v2_search") { hdc::testing::run_golden("search"); }
  TEST_CASE("golden_rng") { hdc::testing::run_golden("rng"); }
  TEST_CASE("golden_next_below") { hdc::testing::run_golden("next_below"); }
  TEST_CASE("golden_v2_encode") { hdc::testing::run_golden("encode"); }
  TEST_CASE("golden_quantize") { hdc::testing::run_golden("quantize"); }
  TEST_CASE("golden_base_vectors") { hdc::testing::run_golden("base_vectors"); }
  TEST_CASE("golden_level_vectors") { hdc::testing::run_golden("level_vectors"); }
  TEST_CASE("golden_v2_train") { hdc::testing::run_golden("train"); }
  TEST_CASE("golden_v2_predict") { hdc::testing::run_golden("predict"); }
}
