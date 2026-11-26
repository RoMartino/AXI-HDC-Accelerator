// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include <doctest/doctest.h>

#include <clocale>
#include <fstream>
#include <limits>
#include <sstream>
#include <string>
#include <vector>

#include "hdc/dataset.hpp"
#include "support/fixtures.hpp"

using hdc::Dataset;
using hdc::Errc;
using hdc::testing::capture_error;
using hdc::testing::contains;

namespace {

const char* const kHeader = "# features=4 classes=3\n";

Dataset parse(const std::string& text) {
  std::istringstream in(text);
  return Dataset::parse(in, "d.csv");
}

// Parses `text` and checks the FileFormat error cites "d.csv:<line>" and contains `part`.
void rejects(const std::string& text, int line, const std::string& part) {
  const auto e = capture_error([&] { (void)parse(text); });
  CHECK(e.code() == Errc::FileFormat);
  CHECK_MESSAGE(contains(e.what(), "d.csv:" + std::to_string(line)), e.what());
  CHECK_MESSAGE(contains(e.what(), part), e.what());
}

}  // namespace

TEST_SUITE("dataset") {
  TEST_CASE("dataset_loader_reads_valid_file") {
    const Dataset d = Dataset::load(std::string(HDC_TEST_DATA_DIR) + "/tiny_train.csv");
    CHECK(d.features() == 4u);
    CHECK(d.classes() == 3u);
    CHECK(d.size() == 30u);
    CHECK_FALSE(d.empty());
    CHECK(d.class_histogram() == std::vector<std::size_t>{10, 10, 10});
    CHECK(d.label(0) == 1u);
    CHECK(d.sample(0)[0] == 0.505432419);
    CHECK(capture_error([&] { (void)d.sample(30); }).code() == Errc::OutOfRange);
    CHECK(capture_error([&] { (void)d.label(30); }).code() == Errc::OutOfRange);
    const Dataset small = parse(std::string(kHeader) + "2,0,1,0.5,0.25\n");
    CHECK(small.size() == 1u);
    CHECK(small.label(0) == 2u);
    CHECK(small.sample(0)[1] == 1.0);
  }

  TEST_CASE("dataset_loader_reads_committed_iris_if_present") {
    const std::string path = std::string(HDC_TEST_DATA_DIR) + "/../../../datasets/iris/train.csv";
    if (!std::ifstream(path)) {
      MESSAGE("datasets/iris/train.csv not present: skipped");
      return;
    }
    const Dataset d = Dataset::load(path);
    CHECK(d.features() == 4u);
    CHECK(d.classes() == 3u);
    CHECK(d.size() == 120u);
  }

  TEST_CASE("dataset_loader_accepts_crlf") {
    const Dataset d = parse("# features=4 classes=3\r\n0,0.1,0.2,0.3,0.4\r\n1,0.5,0.6,0.7,0.8\r\n");
    CHECK(d.size() == 2u);
    CHECK(d.sample(1)[3] == 0.8);
  }

  TEST_CASE("dataset_loader_ignores_trailing_empty_lines") {
    CHECK(parse(std::string(kHeader) + "0,0.1,0.2,0.3,0.4\n\n\n").size() == 1u);
    CHECK(parse(std::string(kHeader) + "0,0.1,0.2,0.3,0.4\r\n\r\n").size() == 1u);
    CHECK(parse(std::string(kHeader) + "0,0.1,0.2,0.3,0.4").size() == 1u);  // no final newline
  }

  TEST_CASE("dataset_loader_rejects_missing_header") {
    rejects("0,0.1,0.2,0.3,0.4\n", 1, "header");
    rejects("", 1, "header");
    rejects("\xEF\xBB\xBF# features=4 classes=3\n0,0.1,0.2,0.3,0.4\n", 1, "header");  // BOM
  }

  TEST_CASE("dataset_loader_rejects_bad_header") {
    rejects("# features=0 classes=3\n", 1, "features");
    rejects("# features=4\n", 1, "header");
    rejects("# features=4  classes=3\n", 1, "header");
    rejects("# classes=3 features=4\n", 1, "header");
    rejects("# features=04 classes=3\n", 1, "header");
    rejects("# features=4 classes=0\n", 1, "classes");
    rejects("# features=4 classes=70000\n", 1, "classes");
  }

  TEST_CASE("dataset_loader_rejects_extra_comment_lines") {
    rejects(std::string(kHeader) + "# source: UCI\n0,0.1,0.2,0.3,0.4\n", 2, "comment");
  }

  TEST_CASE("dataset_loader_rejects_one_based_labels") {
    rejects(std::string(kHeader) + "1,0.1,0.2,0.3,0.4\n3,0.1,0.2,0.3,0.4\n", 3,
            "labels must be 0-based");
    rejects(std::string(kHeader) + "7,0.1,0.2,0.3,0.4\n", 2, "out of range [0, 3)");
  }

  TEST_CASE("dataset_loader_rejects_negative_label") {
    rejects(std::string(kHeader) + "-1,0.1,0.2,0.3,0.4\n", 2, "label");
    rejects(std::string(kHeader) + "+1,0.1,0.2,0.3,0.4\n", 2, "label");
  }

  TEST_CASE("dataset_loader_rejects_non_integer_label") {
    rejects(std::string(kHeader) + "2.0,0.1,0.2,0.3,0.4\n", 2, "'2.0'");
    rejects(std::string(kHeader) + "01,0.1,0.2,0.3,0.4\n", 2, "label");
    rejects(std::string(kHeader) + "99999999999999999999999,0.1,0.2,0.3,0.4\n", 2, "label");
  }

  TEST_CASE("dataset_loader_rejects_short_row") {
    rejects(std::string(kHeader) + "0,0.1,0.2,0.3\n", 2,
            "expected 5 fields (label + 4 features), got 4");
  }

  TEST_CASE("dataset_loader_rejects_long_row") {
    rejects(std::string(kHeader) + "0,0.1,0.2,0.3,0.4,0.5\n", 2, "got 6");
  }

  TEST_CASE("dataset_loader_rejects_non_numeric_field") {
    rejects(std::string(kHeader) + "0,0.1,abc,0.3,0.4\n", 2, "field 3");
    rejects(std::string(kHeader) + "0,0.1,0x1p-2,0.3,0.4\n", 2, "field 3");
    rejects(std::string(kHeader) + "0,0.1,0.2.3,0.3,0.4\n", 2, "field 3");
    rejects(std::string(kHeader) + "0,0.1, 0.2,0.3,0.4\n", 2, "field 3");
  }

  TEST_CASE("dataset_loader_rejects_nan_and_inf") {
    rejects(std::string(kHeader) + "0,nan,0.2,0.3,0.4\n", 2, "field 2");
    rejects(std::string(kHeader) + "0,0.1,inf,0.3,0.4\n", 2, "field 3");
    rejects(std::string(kHeader) + "0,0.1,1e999,0.3,0.4\n", 2, "field 3");
  }

  TEST_CASE("dataset_loader_rejects_value_outside_unit_interval") {
    rejects(std::string(kHeader) + "0,0.1,1.5,0.3,0.4\n", 2, "outside [0, 1]");
    rejects(std::string(kHeader) + "0,-0.1,0.5,0.3,0.4\n", 2, "field 2");
  }

  TEST_CASE("dataset_loader_rejects_empty_field") {
    rejects(std::string(kHeader) + "0,0.1,,0.3,0.4\n", 2, "field 3");
    rejects(std::string(kHeader) + ",0.1,0.2,0.3,0.4\n", 2, "label");
  }

  TEST_CASE("dataset_loader_rejects_empty_line_in_middle") {
    rejects(std::string(kHeader) + "0,0.1,0.2,0.3,0.4\n\n1,0.1,0.2,0.3,0.4\n", 3, "empty line");
  }

  TEST_CASE("dataset_loader_rejects_no_samples") {
    const auto e = capture_error([] { (void)parse(std::string(kHeader) + "\n"); });
    CHECK(e.code() == Errc::FileFormat);
    CHECK(contains(e.what(), "no samples"));
  }

  TEST_CASE("dataset_loader_rejects_legacy_csv") {
    rejects("sepal length,sepal width,petal length,petal width,class\n0.08,0.66,0.0,0.04,0\n", 1,
            "header");
  }

  TEST_CASE("dataset_loader_accepts_subnormal_values") {
    const Dataset d = parse(std::string(kHeader) + "0,1e-310,4.9e-324,0.5,1\n");
    CHECK(d.sample(0)[0] == 1e-310);
    CHECK(d.sample(0)[1] > 0.0);
    CHECK(parse(std::string(kHeader) + "0,1e-999999,0.5,0.5,1\n").sample(0)[0] ==
          0.0);  // underflow to 0, as verify_csv
  }

  TEST_CASE("dataset_loader_accepts_p7_number_forms") {
    const Dataset d = parse(std::string(kHeader) + "0,0,1,1e-05,0.142857143\n");
    CHECK(d.sample(0)[0] == 0.0);
    CHECK(d.sample(0)[1] == 1.0);
    CHECK(d.sample(0)[2] == 1e-05);
    CHECK(d.sample(0)[3] == 0.142857143);
  }

  TEST_CASE("dataset_loader_is_locale_independent") {
    if (std::setlocale(LC_NUMERIC, "it_IT.UTF-8") == nullptr &&
        std::setlocale(LC_NUMERIC, "de_DE.UTF-8") == nullptr) {
      MESSAGE("no comma-decimal locale installed: skipped");
      return;
    }
    const Dataset d = parse(std::string(kHeader) + "0,0.5,0.25,0.125,1\n");
    std::setlocale(LC_NUMERIC, "C");
    CHECK(d.sample(0)[0] == 0.5);
    CHECK(d.sample(0)[2] == 0.125);
  }

  TEST_CASE("dataset_loader_reports_missing_file") {
    const auto e = capture_error([] { (void)Dataset::load("/nonexistent/train.csv"); });
    CHECK(e.code() == Errc::SystemError);
    CHECK(contains(e.what(), "/nonexistent/train.csv"));
  }

  TEST_CASE("dataset_add_validates") {
    Dataset d(2, 2);
    d.add(1, std::vector<double>{0.0, 1.0});
    CHECK(d.size() == 1u);
    CHECK(capture_error([&] { d.add(2, std::vector<double>{0.0, 1.0}); }).code() ==
          Errc::OutOfRange);
    CHECK(capture_error([&] { d.add(0, std::vector<double>{0.0}); }).code() ==
          Errc::DimensionMismatch);
    CHECK(capture_error([&] { d.add(0, std::vector<double>{0.0, 2.0}); }).code() ==
          Errc::InvalidArgument);
    CHECK(capture_error([&] {
            d.add(0, std::vector<double>{0.0, std::numeric_limits<double>::quiet_NaN()});
          }).code() == Errc::InvalidArgument);
    CHECK(capture_error([] { Dataset bad(0, 2); }).code() == Errc::InvalidArgument);
  }
}
