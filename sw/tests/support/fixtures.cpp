// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "support/fixtures.hpp"

#include <doctest/doctest.h>

#include <exception>
#include <string>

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

}  // namespace hdc::testing
