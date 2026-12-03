// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
// Minimal ordered JSON builder (C++11, no dependencies). Produces one line.
#ifndef V1DIAG_JSON_HPP
#define V1DIAG_JSON_HPP

#include <stdint.h>

#include <string>
#include <utility>
#include <vector>

namespace v1diag {

class Json {
 public:
  enum Kind { NUL, BOOL, INT, UINT, DBL, STR, ARR, OBJ };
  Json() : kind_(NUL), b_(false), i_(0), u_(0), d_(0) {}
  static Json null() { return Json(); }
  static Json boolean(bool v);
  static Json integer(int64_t v);
  static Json uinteger(uint64_t v);
  static Json number(double v);
  static Json string(const std::string& v);
  static Json array();
  static Json object();

  // Object: set (replaces an existing key, keeps insertion order).
  Json& set(const std::string& key, const Json& value);
  Json& set(const std::string& key, const std::string& v) { return set(key, string(v)); }
  Json& set(const std::string& key, const char* v) { return set(key, string(v)); }
  Json& set(const std::string& key, bool v) { return set(key, boolean(v)); }
  Json& set(const std::string& key, int v) { return set(key, integer(v)); }
  Json& set(const std::string& key, unsigned v) { return set(key, uinteger(v)); }
  Json& set(const std::string& key, long v) { return set(key, integer(v)); }
  Json& set(const std::string& key, unsigned long v) { return set(key, uinteger(v)); }
  Json& set(const std::string& key, long long v) { return set(key, integer(v)); }
  Json& set(const std::string& key, unsigned long long v) { return set(key, uinteger(v)); }
  Json& set(const std::string& key, double v) { return set(key, number(v)); }
  // Array: append.
  Json& push(const Json& value);
  Json& push(const std::string& v) { return push(string(v)); }
  Json& push(uint64_t v) { return push(uinteger(v)); }

  const Json* get(const std::string& key) const;  // object lookup, 0 if absent
  Kind kind() const { return kind_; }
  size_t size() const { return kind_ == ARR ? arr_.size() : obj_.size(); }
  const std::string& str() const { return s_; }
  bool as_bool() const { return b_; }
  std::string dump() const;

  static std::string escape(const std::string& s);

 private:
  void dump_to(std::string& out) const;
  Kind kind_;
  bool b_;
  int64_t i_;
  uint64_t u_;
  double d_;
  std::string s_;
  std::vector<Json> arr_;
  std::vector<std::pair<std::string, Json> > obj_;
};

}  // namespace v1diag

#endif
