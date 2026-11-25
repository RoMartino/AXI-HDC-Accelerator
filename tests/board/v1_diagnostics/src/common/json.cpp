// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "json.hpp"

#include <math.h>
#include <stdio.h>

namespace v1diag {

Json Json::boolean(bool v) {
  Json j;
  j.kind_ = BOOL;
  j.b_ = v;
  return j;
}
Json Json::integer(int64_t v) {
  Json j;
  j.kind_ = INT;
  j.i_ = v;
  return j;
}
Json Json::uinteger(uint64_t v) {
  Json j;
  j.kind_ = UINT;
  j.u_ = v;
  return j;
}
Json Json::number(double v) {
  Json j;
  j.kind_ = DBL;
  j.d_ = v;
  return j;
}
Json Json::string(const std::string& v) {
  Json j;
  j.kind_ = STR;
  j.s_ = v;
  return j;
}
Json Json::array() {
  Json j;
  j.kind_ = ARR;
  return j;
}
Json Json::object() {
  Json j;
  j.kind_ = OBJ;
  return j;
}

Json& Json::set(const std::string& key, const Json& value) {
  if (kind_ != OBJ) {
    *this = object();
  }
  for (size_t i = 0; i < obj_.size(); ++i) {
    if (obj_[i].first == key) {
      obj_[i].second = value;
      return *this;
    }
  }
  obj_.push_back(std::make_pair(key, value));
  return *this;
}

Json& Json::push(const Json& value) {
  if (kind_ != ARR) *this = array();
  arr_.push_back(value);
  return *this;
}

const Json* Json::get(const std::string& key) const {
  for (size_t i = 0; i < obj_.size(); ++i)
    if (obj_[i].first == key) return &obj_[i].second;
  return 0;
}

std::string Json::escape(const std::string& s) {
  std::string out;
  out.reserve(s.size() + 2);
  for (size_t i = 0; i < s.size(); ++i) {
    unsigned char c = static_cast<unsigned char>(s[i]);
    switch (c) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\n': out += "\\n"; break;
      case '\r': out += "\\r"; break;
      case '\t': out += "\\t"; break;
      case '\b': out += "\\b"; break;
      case '\f': out += "\\f"; break;
      default:
        if (c < 0x20) {
          char b[8];
          snprintf(b, sizeof(b), "\\u%04x", c);
          out += b;
        } else {
          out += static_cast<char>(c);  // UTF-8 passes through unchanged
        }
    }
  }
  return out;
}

void Json::dump_to(std::string& out) const {
  char buf[64];
  switch (kind_) {
    case NUL: out += "null"; break;
    case BOOL: out += b_ ? "true" : "false"; break;
    case INT: snprintf(buf, sizeof(buf), "%lld", static_cast<long long>(i_)); out += buf; break;
    case UINT: snprintf(buf, sizeof(buf), "%llu", static_cast<unsigned long long>(u_)); out += buf; break;
    case DBL:
      if (isnan(d_) || isinf(d_)) {
        out += "null";
      } else {
        snprintf(buf, sizeof(buf), "%.9g", d_);
        out += buf;
      }
      break;
    case STR: out += '"'; out += escape(s_); out += '"'; break;
    case ARR:
      out += '[';
      for (size_t i = 0; i < arr_.size(); ++i) {
        if (i) out += ',';
        arr_[i].dump_to(out);
      }
      out += ']';
      break;
    case OBJ:
      out += '{';
      for (size_t i = 0; i < obj_.size(); ++i) {
        if (i) out += ',';
        out += '"';
        out += escape(obj_[i].first);
        out += "\":";
        obj_[i].second.dump_to(out);
      }
      out += '}';
      break;
  }
}

std::string Json::dump() const {
  std::string out;
  dump_to(out);
  return out;
}

}  // namespace v1diag
