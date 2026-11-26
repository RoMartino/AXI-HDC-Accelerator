// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <doctest/doctest.h>

#include <cstdint>
#include <string>
#include <utility>
#include <vector>

#include "hdc/hardware.hpp"
#include "hdc/rng.hpp"
#include "hdc/spm_layout.hpp"
#include "support/fixtures.hpp"
#include "support/layout_checker.hpp"

using hdc::Errc;
using hdc::ModelShape;
using hdc::ModelSpmLayout;
using hdc::SpmAddr;
using hdc::SpmGeometry;
using hdc::SpmLayout;
using hdc::SpmRequest;
using hdc::testing::capture_error;
using hdc::testing::check_layout;
using hdc::testing::contains;
using hdc::testing::disjoint;

namespace {

const SpmGeometry kZybo{4, 65536, 64, 16};

void check_model_layout(const ModelSpmLayout& l) {
  const auto violations = check_layout(l.layout());
  for (const auto& v : violations) FAIL_CHECK(v);
  CHECK(violations.empty());
}

}  // namespace

TEST_SUITE("spm_layout") {
  TEST_CASE("hardware_info_derived_sizes") {
    const hdc::HardwareInfo hw = hdc::testing::zybo_info();
    CHECK(hw.row_bytes() == 64u);
    CHECK(hw.bank_bytes() == 65536u);
    CHECK(hw.to_string() ==
          "HDC accelerator 2.0.0: SIMD=16 SPM_NUM=4 COUNTER_BITS=16 ADDR_WIDTH=16 perf=yes");
    const SpmGeometry g = SpmGeometry::from(hw);
    CHECK(g.banks == 4u);
    CHECK(g.bank_bytes == 65536u);
    CHECK(g.row_bytes == 64u);
    CHECK(g.addr_width == 16u);
    CHECK(hdc::Version{2, 1, 3}.to_string() == "2.1.3");
  }

  TEST_CASE("spm_addr_bank_offset_and_at") {
    const SpmAddr a = SpmAddr::at(2, 0x80, 16);
    CHECK(a.value() == 0x20080u);
    CHECK(a.bank(16) == 2u);
    CHECK(a.offset(16) == 0x80u);
    CHECK((a + 0x40).value() == 0x200C0u);
    CHECK(a == SpmAddr(0x20080));
    CHECK(a != SpmAddr(0));
    CHECK(capture_error([] { (void)SpmAddr::at(0, 0x10000, 16); }).code() == Errc::OutOfRange);
    CHECK(capture_error([] { (void)SpmAddr::at(0, 0, 64); }).code() == Errc::OutOfRange);
    CHECK(capture_error([] { (void)SpmAddr::at(0, 0, 200); }).code() == Errc::OutOfRange);
    CHECK(capture_error([] { (void)(SpmAddr(0xFFFFFFF0u) + 0x20); }).code() == Errc::OutOfRange);
  }

  TEST_CASE("spm_layout_isolet_fits_d1024") {
    const auto l = ModelSpmLayout::plan(kZybo, ModelShape{1024, 16, 617, 10, 26, true});
    CHECK(l.base_vectors().segments.size() == 2);
    CHECK(l.base_vectors().total_bytes() == 617u * 128u);
    CHECK(disjoint(l.level_vectors().banks(), l.base_vectors().banks()));
    CHECK(disjoint(l.query().banks(), l.class_counters().banks()));
    CHECK(disjoint(l.query().banks(), l.prototypes().banks()));
    CHECK(disjoint(l.bind_tmp().banks(), l.accumulator().banks()));
    CHECK(disjoint(l.bind_tmp().banks(), l.zero_counters().banks()));
    CHECK(l.class_counters().total_bytes() == 26u * 2048u);
    CHECK(l.distances().total_bytes() == 26u * 64u);
    CHECK(l.search_result().total_bytes() == 64u);
    std::uint32_t used = 0;
    for (std::uint32_t b = 0; b < 4; ++b) used += l.layout().used_bytes(b);
    CHECK(used == 142912u);
    check_model_layout(l);
  }

  TEST_CASE("spm_layout_ucihar_fits_d1024") {
    const auto l = ModelSpmLayout::plan(kZybo, ModelShape{1024, 16, 561, 10, 6, true});
    CHECK(l.base_vectors().segments.size() == 2);
    check_model_layout(l);
  }

  TEST_CASE("spm_layout_iris_fits_d1024") {
    const auto l = ModelSpmLayout::plan(kZybo, ModelShape{1024, 16, 4, 10, 3, true});
    CHECK(l.base_vectors().segments.size() == 1);
    check_model_layout(l);
  }

  TEST_CASE("spm_layout_reports_overflow") {
    SUBCASE("total capacity") {
      const auto e = capture_error(
          [] { (void)ModelSpmLayout::plan(kZybo, ModelShape{8192, 16, 617, 10, 26, true}); });
      CHECK(e.code() == Errc::LayoutDoesNotFit);
      CHECK(contains(e.what(), "base_vectors"));
      CHECK(contains(e.what(), "631808"));
      CHECK(contains(e.what(), "262144"));
    }
    SUBCASE("array larger than a bank") {
      const auto e = capture_error(
          [] { (void)ModelSpmLayout::plan(kZybo, ModelShape{1024, 16, 4, 10, 600, false}); });
      CHECK(e.code() == Errc::LayoutDoesNotFit);
      CHECK(contains(e.what(), "prototypes"));
      CHECK(contains(e.what(), "76800"));
      CHECK(contains(e.what(), "65536"));
      CHECK(contains(e.what(), "short by 11264"));
    }
    SUBCASE("every oversized array is named") {
      const std::vector<SpmRequest> r{
          {"a", 64, 1600, false}, {"b", 64, 1100, false}, {"c", 64, 4, false}};
      const auto e = capture_error([&] { (void)SpmLayout::plan(kZybo, r, {}); });
      CHECK(e.code() == Errc::LayoutDoesNotFit);
      CHECK(contains(e.what(), "a: 102400 B"));
      CHECK(contains(e.what(), "b: 70400 B"));
      CHECK_FALSE(contains(e.what(), "c:"));
    }
    SUBCASE("separation impossible with one bank") {
      const auto e = capture_error([] {
        (void)ModelSpmLayout::plan(SpmGeometry{1, 65536, 64, 16},
                                   ModelShape{1024, 16, 4, 10, 3, true});
      });
      CHECK(e.code() == Errc::LayoutDoesNotFit);
      CHECK(contains(e.what(), "base_vectors / level_vectors"));
      CHECK(contains(e.what(), "bind_tmp / accumulator"));
    }
    SUBCASE("search failure names only the arrays that are short") {
      // two banks; z (70400 B) needs both, but x and y must not share a bank with z
      const std::vector<SpmRequest> r{
          {"z", 64, 1100, true}, {"x", 64, 100, false}, {"y", 64, 100, false}};
      const auto e = capture_error([&] {
        (void)SpmLayout::plan(SpmGeometry{2, 65536, 64, 16}, r, {{"x", "z"}, {"y", "z"}});
      });
      CHECK(e.code() == Errc::LayoutDoesNotFit);
      CHECK(contains(e.what(), "z: needs 70400 B"));
      CHECK(contains(e.what(), "short by 4864 B"));
      CHECK_FALSE(contains(e.what(), "fits alone"));
      CHECK(contains(e.what(), "short by"));
      CHECK(contains(e.what(), "excluded by x"));
    }
  }

  TEST_CASE("spm_layout_reports_search_limit_distinctly") {
    const auto e = capture_error([] {
      (void)SpmLayout::plan(kZybo, {{"x", 64, 10, true}, {"y", 64, 10, true}, {"z", 64, 10, false}},
                            {}, 1);
    });
    CHECK(e.code() == Errc::LayoutDoesNotFit);
    CHECK(contains(e.what(), "not proven infeasible"));
  }

  TEST_CASE("spm_layout_rejects_malformed_requests") {
    CHECK(capture_error([] { (void)SpmLayout::plan(kZybo, {{"x", 32, 1, false}}, {}); }).code() ==
          Errc::InvalidArgument);
    CHECK(capture_error([] { (void)SpmLayout::plan(kZybo, {{"x", 64, 0, false}}, {}); }).code() ==
          Errc::InvalidArgument);
    CHECK(capture_error([] {
            (void)SpmLayout::plan(kZybo, {{"x", 64, 1, false}, {"x", 64, 1, false}}, {});
          }).code() == Errc::InvalidArgument);
    CHECK(capture_error([] {
            (void)SpmLayout::plan(kZybo, {{"x", 64, 1, false}}, {{"x", "y"}});
          }).code() == Errc::InvalidArgument);
    CHECK(capture_error([] {
            (void)SpmLayout::plan(SpmGeometry{4, 65536, 64, 15}, {{"x", 64, 1, false}}, {});
          }).code() == Errc::InvalidArgument);
    CHECK(capture_error([] {
            (void)ModelSpmLayout::plan(kZybo, ModelShape{1056, 16, 4, 10, 3, true});
          }).code() == Errc::InvalidArgument);
  }

  TEST_CASE("spm_layout_is_deterministic") {
    const auto a = ModelSpmLayout::plan(kZybo, ModelShape{1024, 16, 617, 10, 26, true});
    const auto b = ModelSpmLayout::plan(kZybo, ModelShape{1024, 16, 617, 10, 26, true});
    CHECK(a.layout().describe() == b.layout().describe());
    REQUIRE(a.layout().arrays().size() == b.layout().arrays().size());
    for (std::size_t i = 0; i < a.layout().arrays().size(); ++i) {
      CHECK(a.layout().arrays()[i].element(0) == b.layout().arrays()[i].element(0));
    }
    CHECK(contains(a.layout().describe(), "base_vectors"));
  }

  TEST_CASE("spm_layout_element_addresses_span_segments") {
    const auto l = ModelSpmLayout::plan(kZybo, ModelShape{1024, 16, 617, 10, 26, true});
    const hdc::SpmArray& bv = l.base_vectors();
    REQUIRE(bv.segments.size() == 2);
    const hdc::SpmSegment& s0 = bv.segments[0];
    const hdc::SpmSegment& s1 = bv.segments[1];
    CHECK(bv.element(0) == s0.base);
    CHECK(bv.element(1) == s0.base + 128);
    CHECK(bv.element(s1.first) == s1.base);
    CHECK(bv.element(616) == s1.base + (616 - s1.first) * 128);
    CHECK(capture_error([&] { (void)bv.element(617); }).code() == Errc::OutOfRange);
    CHECK(s0.bank != s1.bank);
    CHECK(bv.banks().size() == 2);
  }

  TEST_CASE("spm_layout_inference_only_omits_class_counters") {
    const auto l = ModelSpmLayout::plan(kZybo, ModelShape{1024, 16, 617, 10, 26, false});
    CHECK(capture_error([&] { (void)l.class_counters(); }).code() == Errc::InvalidArgument);
    CHECK(capture_error([&] { (void)l.layout().array("class_counters"); }).code() ==
          Errc::InvalidArgument);
    CHECK(l.prototypes().total_bytes() == 26u * 128u);
    check_model_layout(l);
  }

  TEST_CASE("spm_layout_matches_brute_force_on_small_instances") {
    hdc::Xoshiro128ss g(4141);
    int fits = 0, fails = 0;
    for (int it = 0; it < 1000; ++it) {
      const std::uint32_t banks = 1 + g.next_below(3);
      const std::uint32_t aw = 8 + g.next_below(2);  // 256 or 512 B per bank, 64 B rows
      const SpmGeometry geom{banks, 1u << aw, 64, aw};
      const std::uint32_t n = 1 + g.next_below(4);
      std::vector<SpmRequest> req;
      for (std::uint32_t i = 0; i < n; ++i) {
        req.push_back(SpmRequest{"a" + std::to_string(i), 64 * (1 + g.next_below(3)),
                                 1 + g.next_below(4), g.next_below(2) == 1});
      }
      std::vector<std::pair<std::string, std::string>> sep;
      const std::uint32_t pairs = n > 1 ? g.next_below(3) : 0;
      for (std::uint32_t p = 0; p < pairs; ++p) {
        const std::uint32_t a = g.next_below(n), b = g.next_below(n);
        if (a != b) sep.emplace_back(req[a].name, req[b].name);
      }
      const bool oracle = hdc::testing::brute_force_fits(geom, req, sep).has_value();
      bool planned = false;
      try {
        const SpmLayout l = SpmLayout::plan(geom, req, sep);
        planned = true;
        const auto v = check_layout(l);
        for (const auto& s : v) FAIL_CHECK("instance ", it, ": ", s);
      } catch (const hdc::Error& e) {
        CHECK(e.code() == Errc::LayoutDoesNotFit);
        CHECK_FALSE(contains(e.what(), "not proven infeasible"));
      }
      if (planned != oracle)
        FAIL_CHECK("instance ", it, ": planner ", planned, ", brute force ", oracle);
      (planned ? fits : fails)++;
    }
    INFO("small instances: ", fits, " fit, ", fails, " do not");
    CHECK(fits > 50);
    CHECK(fails > 50);
  }

  TEST_CASE("spm_layout_plan_review_counterexample_needs_uneven_split") {
    // The greedy split of the first plan (fill the first bank of a subset) fails here: a takes
    // 4 rows of bank 0 and 1 of bank 1, then d (2 rows) goes to bank 1 and e, which must not share
    // a bank with d, finds no room. A layout exists: a = 3 + 2 rows, d in bank 1, e in bank 0.
    const SpmGeometry two_small{2, 256, 64, 8};
    const std::vector<SpmRequest> r{{"a", 64, 5, true}, {"d", 128, 1, false}, {"e", 64, 1, false}};
    const std::vector<std::pair<std::string, std::string>> sep{{"d", "e"}};
    REQUIRE(hdc::testing::brute_force_fits(two_small, r, sep).has_value());
    const SpmLayout l = SpmLayout::plan(two_small, r, sep);
    CHECK(check_layout(l).empty());
    CHECK(l.array("a").banks().size() == 2);
    CHECK(disjoint(l.array("d").banks(), l.array("e").banks()));
  }

  TEST_CASE("spm_layout_identical_banks_do_not_exhaust_the_budget") {
    // D 4096, CB 4, F = L = K = 64 on the Zybo geometry: with the symmetry of identical banks the
    // search proves that the class counters do not fit (instead of "not proven infeasible").
    const auto e = capture_error(
        [] { (void)ModelSpmLayout::plan(kZybo, ModelShape{4096, 4, 64, 64, 64, true}); });
    CHECK(e.code() == Errc::LayoutDoesNotFit);
    CHECK_FALSE(contains(e.what(), "not proven infeasible"));
    CHECK(contains(e.what(), "class_counters"));
    CHECK(contains(e.what(), "short by 2048 B"));
  }

  TEST_CASE("spm_layout_model_shapes_never_hit_the_budget") {
    int fit = 0, proven = 0;
    for (std::uint32_t dim : {2048u, 4096u}) {
      for (std::uint32_t cb : {4u, 8u}) {
        for (std::uint32_t f : {16u, 32u, 64u}) {
          for (std::uint32_t lv : {16u, 32u, 64u}) {
            for (std::uint32_t k : {16u, 32u, 64u}) {
              try {
                (void)ModelSpmLayout::plan(kZybo, ModelShape{dim, cb, f, lv, k, true});
                ++fit;
              } catch (const hdc::Error& err) {
                CHECK_MESSAGE(err.code() == Errc::LayoutDoesNotFit, "D ", dim, " CB ", cb, " F ", f,
                              " L ", lv, " K ", k, ": ", err.what());
                CHECK_MESSAGE(!contains(err.what(), "not proven infeasible"), "D ", dim, " CB ", cb,
                              " F ", f, " L ", lv, " K ", k);
                ++proven;
              }
            }
          }
        }
      }
    }
    INFO(fit, " shapes fit, ", proven, " proven not to fit");
    CHECK(fit + proven > 50);
  }

  TEST_CASE("model_layout_rejects_counter_block_overflow") {
    // hv * CB beyond 32 bits: D = 2^31 + 1024, CB = 16 would wrap the counter block to 2048 B
    const auto e = capture_error([] {
      (void)ModelSpmLayout::plan(kZybo, ModelShape{(1u << 31) + 1024, 16, 4, 10, 3, true});
    });
    CHECK(e.code() == Errc::InvalidArgument);
    CHECK(contains(e.what(), "counter block"));
  }

  TEST_CASE("spm_layout_search_is_small_for_model_problems") {
    for (const ModelShape& s :
         {ModelShape{1024, 16, 4, 10, 3, true}, ModelShape{1024, 16, 617, 10, 26, true},
          ModelShape{1024, 16, 561, 10, 6, true}}) {
      const auto l = ModelSpmLayout::plan(kZybo, s);
      INFO("features ", s.features, ": ", l.layout().search_nodes(), " nodes");
      CHECK(l.layout().search_nodes() < 10000u);
    }
  }
}
