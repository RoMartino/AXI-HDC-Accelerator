// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/dataset.hpp"

#include <locale.h>
#include <stdlib.h>

#include <algorithm>
#include <cerrno>
#include <cmath>
#include <fstream>
#include <sstream>
#include <string_view>

#include "hdc/error.hpp"

namespace hdc {

namespace {

constexpr std::uint32_t kMaxFeatures = 1048576;
constexpr std::uint32_t kMaxClasses = 65536;

// The "C" locale, so that '.' is the decimal point whatever setlocale() the program did.
locale_t c_locale() {
  static const locale_t loc = newlocale(LC_ALL_MASK, "C", static_cast<locale_t>(nullptr));
  return loc;
}

bool all_digits(std::string_view s) {
  return !s.empty() && std::all_of(s.begin(), s.end(), [](char c) { return c >= '0' && c <= '9'; });
}

// Decimal without sign or leading zeros ("0" itself is fine); false on overflow above `max`.
bool parse_count(std::string_view s, std::uint64_t max, std::uint64_t& out) {
  if (!all_digits(s) || (s.size() > 1 && s[0] == '0')) return false;
  std::uint64_t v = 0;
  for (char c : s) {
    v = v * 10 + static_cast<std::uint64_t>(c - '0');
    if (v > max) return false;
  }
  out = v;
  return true;
}

class LineError {
 public:
  LineError(const std::string& source, std::size_t line) : source_(source), line_(line) {}
  Error operator()(const std::string& what) const {
    return Error(Errc::FileFormat, source_ + ":" + std::to_string(line_) + ": " + what);
  }
  Error field(std::size_t j, const std::string& what) const {
    return Error(Errc::FileFormat, source_ + ":" + std::to_string(line_) + ": field " +
                                       std::to_string(j) + ": " + what);
  }

 private:
  const std::string& source_;
  std::size_t line_;
};

void parse_header(std::string_view line, const LineError& err, std::uint32_t& features,
                  std::uint32_t& classes) {
  const std::string_view kPrefix = "# features=", kMiddle = " classes=";
  const std::string usage =
      "missing or malformed header (expected '# features=<n> classes=<k>', as written by "
      "datasets/prepare.py)";
  if (line.substr(0, kPrefix.size()) != kPrefix) throw err(usage);
  const std::size_t mid = line.find(kMiddle, kPrefix.size());
  if (mid == std::string_view::npos) throw err(usage);
  const std::string_view f = line.substr(kPrefix.size(), mid - kPrefix.size());
  const std::string_view k = line.substr(mid + kMiddle.size());
  std::uint64_t fv = 0, kv = 0;
  if (!parse_count(f, kMaxFeatures, fv)) {
    throw err(all_digits(f) && f[0] != '0'
                  ? "features=" + std::string(f) + " exceeds " + std::to_string(kMaxFeatures)
                  : usage);
  }
  if (!parse_count(k, kMaxClasses, kv)) {
    throw err(all_digits(k) && k[0] != '0'
                  ? "classes=" + std::string(k) + " exceeds " + std::to_string(kMaxClasses)
                  : usage);
  }
  if (fv == 0) throw err("features=0: at least one feature is needed");
  if (kv == 0) throw err("classes=0: at least one class is needed");
  features = static_cast<std::uint32_t>(fv);
  classes = static_cast<std::uint32_t>(kv);
}

double parse_value(std::string_view field, const LineError& err, std::size_t j) {
  const std::string text(field);
  const bool charset_ok = !text.empty() && std::all_of(text.begin(), text.end(), [](char c) {
    return (c >= '0' && c <= '9') || c == '+' || c == '-' || c == '.' || c == 'e' || c == 'E';
  });
  if (!charset_ok) throw err.field(j, "'" + text + "' is not a decimal number");
  char* end = nullptr;
  errno = 0;
  const double v = strtod_l(text.c_str(), &end, c_locale());
  if (end != text.c_str() + text.size())
    throw err.field(j, "'" + text + "' is not a decimal number");
  // overflow gives +-HUGE_VAL (not finite); underflow (subnormal or 0, errno ERANGE) is accepted,
  // as Python's float() in datasets/prepare.py:verify_csv
  if (!std::isfinite(v)) throw err.field(j, "'" + text + "' is not a finite number");
  if (v < 0.0 || v > 1.0)
    throw err.field(
        j, "value " + text + " outside [0, 1] (features are normalised by datasets/prepare.py)");
  return v;
}

}  // namespace

Dataset::Dataset(std::uint32_t features, std::uint32_t classes)
    : features_(features), classes_(classes) {
  if (features == 0 || features > kMaxFeatures || classes == 0 || classes > kMaxClasses) {
    throw Error(Errc::InvalidArgument, "Dataset: " + std::to_string(features) + " features and " +
                                           std::to_string(classes) + " classes (need [1, " +
                                           std::to_string(kMaxFeatures) + "] and [1, " +
                                           std::to_string(kMaxClasses) + "])");
  }
}

Dataset Dataset::load(const std::string& path) {
  std::ifstream in(path, std::ios::binary);
  if (!in) throw Error::system("cannot open dataset " + path, errno != 0 ? errno : ENOENT);
  return parse(in, path);
}

Dataset Dataset::parse(std::istream& in, const std::string& source) {
  std::ostringstream all;
  all << in.rdbuf();
  const std::string text = all.str();
  std::vector<std::string_view> lines;
  for (std::size_t pos = 0; pos <= text.size();) {
    std::size_t end = text.find('\n', pos);
    if (end == std::string::npos) end = text.size();
    std::string_view line(text.data() + pos, end - pos);
    if (!line.empty() && line.back() == '\r') line.remove_suffix(1);
    lines.push_back(line);
    if (end == text.size()) break;
    pos = end + 1;
  }
  std::uint32_t features = 0, classes = 0;
  parse_header(lines.empty() ? std::string_view() : lines[0], LineError(source, 1), features,
               classes);
  Dataset d(features, classes);
  std::size_t last = lines.size();
  while (last > 1 && lines[last - 1].empty()) --last;  // empty lines at the end are ignored
  std::vector<double> row(features);
  for (std::size_t i = 1; i < last; ++i) {
    const LineError err(source, i + 1);
    const std::string_view line = lines[i];
    if (line.empty()) throw err("empty line before the end of the file");
    if (line[0] == '#') throw err("comment lines are not allowed after the header");
    std::vector<std::string_view> fields;
    for (std::size_t pos = 0;;) {
      const std::size_t comma = line.find(',', pos);
      fields.push_back(
          line.substr(pos, comma == std::string_view::npos ? std::string_view::npos : comma - pos));
      if (comma == std::string_view::npos) break;
      pos = comma + 1;
    }
    if (fields.size() != static_cast<std::size_t>(features) + 1) {
      throw err("expected " + std::to_string(features + 1) + " fields (label + " +
                std::to_string(features) + " features), got " + std::to_string(fields.size()));
    }
    std::uint64_t label = 0;
    if (!parse_count(fields[0], 0xFFFFFFFFull, label)) {
      throw err.field(1, "label '" + std::string(fields[0]) + "' is not a non-negative integer");
    }
    if (label >= classes) {
      std::string what =
          "label " + std::to_string(label) + " out of range [0, " + std::to_string(classes) + ")";
      if (label == classes)
        what += "; labels must be 0-based (regenerate with datasets/prepare.py)";
      throw err.field(1, what);
    }
    for (std::uint32_t f = 0; f < features; ++f) row[f] = parse_value(fields[f + 1], err, f + 2);
    d.values_.insert(d.values_.end(), row.begin(), row.end());
    d.labels_.push_back(static_cast<std::uint32_t>(label));
  }
  if (d.empty()) throw Error(Errc::FileFormat, source + ": no samples");
  return d;
}

void Dataset::add(std::uint32_t label, Span<const double> features) {
  if (label >= classes_) {
    throw Error(Errc::OutOfRange, "Dataset::add: label " + std::to_string(label) + " outside [0, " +
                                      std::to_string(classes_) + ")");
  }
  if (features.size() != features_) {
    throw Error(Errc::DimensionMismatch, "Dataset::add: " + std::to_string(features.size()) +
                                             " values for " + std::to_string(features_) +
                                             " features");
  }
  for (double v : features) {
    if (!std::isfinite(v) || v < 0.0 || v > 1.0) {
      throw Error(Errc::InvalidArgument, "Dataset::add: value outside [0, 1] or not finite");
    }
  }
  values_.insert(values_.end(), features.begin(), features.end());
  labels_.push_back(label);
}

Span<const double> Dataset::sample(std::size_t i) const {
  if (i >= labels_.size()) {
    throw Error(Errc::OutOfRange, "Dataset: sample " + std::to_string(i) + " outside [0, " +
                                      std::to_string(labels_.size()) + ")");
  }
  return Span<const double>(values_.data() + i * features_, features_);
}

std::uint32_t Dataset::label(std::size_t i) const {
  if (i >= labels_.size()) {
    throw Error(Errc::OutOfRange, "Dataset: sample " + std::to_string(i) + " outside [0, " +
                                      std::to_string(labels_.size()) + ")");
  }
  return labels_[i];
}

std::vector<std::size_t> Dataset::class_histogram() const {
  std::vector<std::size_t> h(classes_, 0);
  for (std::uint32_t l : labels_) ++h[l];
  return h;
}

}  // namespace hdc
