// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "support/hdcvec.hpp"

#include <algorithm>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <set>
#include <sstream>

#include "hdc/error.hpp"

namespace hdc::testing {

namespace {

const char* const kOps[] = {"bind",       "bundle",   "clip",         "permute",      "sim",
                            "search",     "encode",   "train",        "predict",      "rng",
                            "next_below", "quantize", "base_vectors", "level_vectors"};
const char* const kCaseParams[] = {"k", "n", "classes", "bulk", "seed", "count", "d"};
const char* const kConfigKeys[] = {"d", "simd", "cb", "layout", "seed"};

bool is_space(char c) { return c == ' ' || c == '\t' || c == '\r' || c == '\v' || c == '\f'; }

std::vector<std::string_view> split(std::string_view line) {
  std::vector<std::string_view> tokens;
  std::size_t i = 0;
  while (i < line.size()) {
    while (i < line.size() && is_space(line[i])) ++i;
    std::size_t j = i;
    while (j < line.size() && !is_space(line[j])) ++j;
    if (j > i) tokens.push_back(line.substr(i, j - i));
    i = j;
  }
  return tokens;
}

bool is_token(std::string_view s) {
  if (s.empty()) return false;
  return std::all_of(s.begin(), s.end(), [](char c) {
    return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' ||
           c == '.' || c == ':' || c == '+' || c == '-';
  });
}

bool is_name(std::string_view s) {
  if (s.empty()) return false;
  const char c0 = s[0];
  if (!((c0 >= 'A' && c0 <= 'Z') || (c0 >= 'a' && c0 <= 'z') || c0 == '_')) return false;
  return std::all_of(s.begin(), s.end(), [](char c) {
    return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_';
  });
}

template <std::size_t N>
bool one_of(std::string_view s, const char* const (&list)[N]) {
  return std::any_of(std::begin(list), std::end(list), [&](const char* x) { return s == x; });
}

class Parser {
 public:
  explicit Parser(std::string source) : source_(std::move(source)) {}

  [[noreturn]] void fail(const std::string& message) const {
    throw hdc::Error(hdc::Errc::FileFormat, source_ + ":" + std::to_string(line_) + ": " + message);
  }

  std::uint64_t integer(std::string_view text, const std::string& what, std::uint64_t max) const {
    if (text.empty() ||
        !std::all_of(text.begin(), text.end(), [](char c) { return c >= '0' && c <= '9'; })) {
      fail(what + " must be a non-negative decimal integer, got '" + std::string(text) + "'");
    }
    std::uint64_t v = 0;
    for (char c : text) {
      const auto digit = static_cast<std::uint64_t>(c - '0');
      if (v > (max - digit) / 10) fail(what + " out of range: " + std::string(text));
      v = v * 10 + digit;
    }
    return v;
  }

  std::map<std::string, std::string> key_values(const std::vector<std::string_view>& tokens,
                                                std::size_t first, bool config) const {
    std::map<std::string, std::string> out;
    for (std::size_t i = first; i < tokens.size(); ++i) {
      const std::string_view t = tokens[i];
      const std::size_t eq = t.find('=');
      if (eq == std::string_view::npos || eq + 1 == t.size()) {
        fail("expected key=value, got '" + std::string(t) + "'");
      }
      const std::string key(t.substr(0, eq));
      const bool known = config ? one_of(key, kConfigKeys) : one_of(key, kCaseParams);
      if (!known) fail("unknown key '" + key + "'");
      if (out.count(key) != 0) fail("duplicate key '" + key + "'");
      out[key] = std::string(t.substr(eq + 1));
    }
    return out;
  }

  HdcvecConfig parse_config(const std::vector<std::string_view>& tokens) const {
    if (tokens[0] != "config") fail("expected the 'config' line");
    auto kv = key_values(tokens, 1, true);
    for (const char* key : kConfigKeys) {
      if (kv.count(key) == 0) fail(std::string("config is missing ") + key);
    }
    HdcvecConfig c;
    c.d = static_cast<std::uint32_t>(integer(kv["d"], "d", 0xFFFFFFFFull));
    c.simd = static_cast<std::uint32_t>(integer(kv["simd"], "simd", 0xFFFFFFFFull));
    c.cb = static_cast<std::uint32_t>(integer(kv["cb"], "cb", 0xFFFFFFFFull));
    c.layout = kv["layout"];
    c.seed = integer(kv["seed"], "seed", 0xFFFFFFFFFFFFFFFFull);
    if (c.d == 0 || c.d % 32 != 0)
      fail("d must be a positive multiple of 32, got " + std::to_string(c.d));
    if (c.simd != 1 && c.simd != 2 && c.simd != 4 && c.simd != 8 && c.simd != 16 && c.simd != 32) {
      fail("simd must be one of 1, 2, 4, 8, 16, 32, got " + std::to_string(c.simd));
    }
    if (c.cb != 4 && c.cb != 8 && c.cb != 16 && c.cb != 32) {
      fail("cb must be one of 4, 8, 16, 32, got " + std::to_string(c.cb));
    }
    if (c.layout != "v1" && c.layout != "v2")
      fail("layout must be v1 or v2, got '" + c.layout + "'");
    return c;
  }

  HdcvecCase parse_case(const std::vector<std::string_view>& tokens) const {
    if (tokens.size() < 3 || tokens[2].substr(0, 3) != "op=") {
      fail("expected 'case <id> op=<op> [k=..] [n=..] [classes=..]'");
    }
    HdcvecCase c;
    c.line = line_;
    c.id = std::string(tokens[1]);
    c.op = std::string(tokens[2].substr(3));
    if (!is_token(c.id)) fail("invalid case id '" + c.id + "'");
    if (!one_of(c.op, kOps)) fail("unknown op '" + c.op + "'");
    for (const auto& kv : key_values(tokens, 3, false)) {
      const std::uint64_t max = kv.first == "seed" ? 0xFFFFFFFFFFFFFFFFull : 0xFFFFFFFFull;
      c.params[kv.first] = integer(kv.second, kv.first, max);
    }
    return c;
  }

  void parse_entry(HdcvecCase& c, const std::vector<std::string_view>& tokens) const {
    const std::string kind(tokens[0]);
    if (tokens.size() < 3) fail("'" + kind + "' needs a name and at least one value");
    const std::string name(tokens[1]);
    if (!is_name(name)) fail("invalid name '" + name + "'");
    const bool is_out = kind == "out";
    if ((is_out ? (c.out.count(name) + c.out_int.count(name)) : c.in.count(name)) != 0) {
      fail("duplicate " + kind + " '" + name + "' in case '" + c.id + "'");
    }
    if (is_out && tokens[2] == "int") {
      if (tokens.size() != 4) fail("expected 'out <name> int <decimal>'");
      c.out_int[name] = integer(tokens[3], name, 0xFFFFFFFFFFFFFFFFull);
      return;
    }
    std::vector<std::uint32_t> words;
    words.reserve(tokens.size() - 2);
    for (std::size_t i = 2; i < tokens.size(); ++i) {
      const std::string_view w = tokens[i];
      std::uint32_t v = 0;
      bool ok = w.size() == 8;
      for (std::size_t k = 0; ok && k < 8; ++k) {
        const char ch = w[k];
        std::uint32_t digit = 0;
        if (ch >= '0' && ch <= '9') {
          digit = static_cast<std::uint32_t>(ch - '0');
        } else if (ch >= 'a' && ch <= 'f') {
          digit = static_cast<std::uint32_t>(ch - 'a' + 10);
        } else if (ch >= 'A' && ch <= 'F') {
          digit = static_cast<std::uint32_t>(ch - 'A' + 10);
        } else {
          ok = false;
        }
        v = (v << 4) | digit;
      }
      if (!ok) fail("expected a word of 8 hexadecimal digits, got '" + std::string(w) + "'");
      words.push_back(v);
    }
    (is_out ? c.out : c.in)[name] = std::move(words);
  }

  HdcvecFile parse(std::string_view text) {
    HdcvecFile file;
    file.path = source_;
    bool header = false, have_config = false, in_case = false;
    std::set<std::string> ids;
    HdcvecCase current;
    std::size_t pos = 0;
    line_ = 0;
    while (pos <= text.size()) {
      std::size_t end = text.find('\n', pos);
      if (end == std::string_view::npos) end = text.size();
      const std::string_view raw = text.substr(pos, end - pos);
      pos = end + 1;
      ++line_;
      for (char ch : raw) {
        if (static_cast<unsigned char>(ch) > 0x7F) fail("non-ASCII byte");
      }
      const auto tokens = split(raw);
      if (tokens.empty() || tokens[0][0] == '#') {
        if (end == text.size()) break;
        continue;
      }
      if (!header) {
        if (tokens[0] != "hdcvec" || tokens.size() != 2) fail("expected the header 'hdcvec 1'");
        if (tokens[1] != "1") fail("unsupported hdcvec version '" + std::string(tokens[1]) + "'");
        header = true;
        file.version = 1;
      } else if (!have_config) {
        file.config = parse_config(tokens);
        have_config = true;
      } else if (!in_case) {
        if (tokens[0] != "case") fail("expected 'case', got '" + std::string(tokens[0]) + "'");
        current = parse_case(tokens);
        if (!ids.insert(current.id).second) fail("duplicate case id '" + current.id + "'");
        in_case = true;
      } else if (tokens[0] == "in" || tokens[0] == "out") {
        parse_entry(current, tokens);
      } else if (tokens.size() == 1 && tokens[0] == "end") {
        file.cases.push_back(std::move(current));
        current = HdcvecCase();
        in_case = false;
      } else {
        fail("expected 'in', 'out' or 'end' in case '" + current.id + "', got '" +
             std::string(tokens[0]) + "'");
      }
      if (end == text.size()) break;
    }
    if (!header || !have_config) {
      throw hdc::Error(hdc::Errc::FileFormat,
                       source_ + ": unexpected end of file before the header and the config line");
    }
    if (in_case) {
      throw hdc::Error(hdc::Errc::FileFormat,
                       source_ + ": unexpected end of file inside case '" + current.id + "'");
    }
    return file;
  }

 private:
  std::string source_;
  std::size_t line_ = 0;
};

}  // namespace

HdcvecFile parse_hdcvec(std::string_view text, const std::string& source) {
  return Parser(source).parse(text);
}

HdcvecFile read_hdcvec(const std::string& path) {
  std::ifstream in(path, std::ios::binary);
  if (!in) throw hdc::Error(hdc::Errc::SystemError, "cannot open " + path);
  std::ostringstream ss;
  ss << in.rdbuf();
  return parse_hdcvec(ss.str(), path);
}

std::vector<std::string> list_hdcvec(const std::string& dir) {
  std::vector<std::string> out;
  std::error_code ec;
  if (!std::filesystem::is_directory(dir, ec)) return out;
  for (const auto& entry : std::filesystem::directory_iterator(dir, ec)) {
    if (entry.is_regular_file() && entry.path().extension() == ".hdcvec") {
      out.push_back(entry.path().string());
    }
  }
  std::sort(out.begin(), out.end());
  return out;
}

double word_pair_to_double(std::uint32_t lo, std::uint32_t hi) {
  const std::uint64_t bits =
      static_cast<std::uint64_t>(lo) | (static_cast<std::uint64_t>(hi) << 32);
  double value = 0;
  static_assert(sizeof(value) == sizeof(bits), "IEEE-754 binary64 expected");
  std::memcpy(&value, &bits, sizeof(value));
  return value;
}

}  // namespace hdc::testing
