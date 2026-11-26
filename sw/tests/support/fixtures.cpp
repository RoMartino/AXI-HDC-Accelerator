// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "support/fixtures.hpp"

#include <doctest/doctest.h>

#include <exception>
#include <string>

#include "hdc/encoder.hpp"
#include "hdc/rng.hpp"

namespace hdc::testing {

hdc::Error capture_error(const std::function<void()>& f) {
  try {
    f();
  } catch (const hdc::Error& e) {
    return e;
  } catch (const std::exception& e) {
    FAIL_CHECK("expected hdc::Error, got std::exception: " << e.what());
    return hdc::Error(hdc::Errc::Internal, "unexpected exception type");
  }
  FAIL_CHECK("expected hdc::Error, nothing was thrown");
  return hdc::Error(hdc::Errc::Internal, "nothing thrown");
}

bool contains(std::string_view text, std::string_view part) {
  return text.find(part) != std::string_view::npos;
}

hdc::HardwareInfo zybo_info() {
  hdc::HardwareInfo hw;
  hw.magic = 0x48444341u;
  hw.version = hdc::Version{2, 0, 0};
  hw.simd = 16;
  hw.spm_num = 4;
  hw.counter_bits = 16;
  hw.addr_width = 16;
  hw.perf_counters = true;
  return hw;
}

hdc::Dataset make_clustered(std::uint32_t features, std::uint32_t classes, std::uint32_t per_class,
                            std::uint64_t seed) {
  hdc::Dataset d(features, classes);
  hdc::Xoshiro128ss g(seed);
  hdc::Xoshiro128ss centres(1000003);  // the same centres for every seed (train and test sets)
  std::vector<std::vector<double>> centre(classes, std::vector<double>(features));
  for (auto& c : centre) {
    for (double& v : c) v = 0.1 + 0.8 * static_cast<double>(centres.next_below(1001)) / 1000.0;
  }
  std::vector<double> x(features);
  for (std::uint32_t c = 0; c < classes; ++c) {
    for (std::uint32_t s = 0; s < per_class; ++s) {
      for (std::uint32_t f = 0; f < features; ++f) {
        const double noise = (static_cast<double>(g.next_below(1001)) / 1000.0 - 0.5) * 0.1;
        const double v = centre[c][f] + noise;
        x[f] = v < 0.0 ? 0.0 : (v > 1.0 ? 1.0 : v);
      }
      d.add(c, x);
    }
  }
  return d;
}

hdc::Model tiny_model(std::uint32_t dim, std::uint32_t counter_bits) {
  const bool minimal = dim < 64;
  const std::uint32_t features = minimal ? 1 : 2, levels = minimal ? 2 : 3,
                      classes = minimal ? 1 : 3;
  hdc::Model m;
  m.config = hdc::EncoderConfig{dim, counter_bits, features, levels, 5};
  m.quant_lo.assign(features, 0.0);
  m.quant_hi.assign(features, 1.0);
  m.quant_lo[0] = -0.25;
  hdc::Xoshiro128ss g(11);
  m.base_vectors = hdc::make_base_vectors(g, features, dim);
  m.level_vectors = hdc::make_level_vectors(g, levels, dim);
  m.prototypes = hdc::make_base_vectors(g, classes, dim);
  for (std::uint32_t c = 0; c < classes; ++c) m.class_counts.push_back(c + 2);
  return m;
}

}  // namespace hdc::testing
