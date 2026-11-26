// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/model_file.hpp"

#include <sys/stat.h>
#include <unistd.h>

#include <cerrno>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <string>

#include "hdc/crc32.hpp"
#include "hdc/error.hpp"

namespace hdc {

bool operator==(const Model& a, const Model& b) noexcept {
  const EncoderConfig& x = a.config;
  const EncoderConfig& y = b.config;
  return x.dim == y.dim && x.counter_bits == y.counter_bits && x.features == y.features &&
         x.levels == y.levels && x.seed == y.seed && a.quant_lo == b.quant_lo &&
         a.quant_hi == b.quant_hi && a.base_vectors == b.base_vectors &&
         a.level_vectors == b.level_vectors && a.prototypes == b.prototypes &&
         a.class_counts == b.class_counts && a.trained_simd == b.trained_simd;
}

ModelExpectations ModelExpectations::for_hardware(const HardwareInfo& info) {
  ModelExpectations e;
  e.counter_bits = info.counter_bits;
  e.row_bytes = info.row_bytes();
  e.bank_bytes = info.bank_bytes();
  e.hardware = true;
  return e;
}

void check_model(const Model& m, const ModelExpectations& e) {
  std::vector<std::string> diff;
  auto field = [&](const char* name, std::uint32_t have, const std::optional<std::uint32_t>& want) {
    if (want && *want != have) {
      diff.push_back(std::string(name) + "=" + std::to_string(have) + " (expected " +
                     std::to_string(*want) + ")");
    }
  };
  field("dim", m.config.dim, e.dim);
  if (e.hardware && e.counter_bits && *e.counter_bits != m.config.counter_bits) {
    diff.push_back("counter_bits=" + std::to_string(m.config.counter_bits) +
                   " but the accelerator has COUNTER_BITS=" + std::to_string(*e.counter_bits));
  } else {
    field("counter_bits", m.config.counter_bits, e.counter_bits);
  }
  field("features", m.config.features, e.features);
  field("levels", m.config.levels, e.levels);
  field("classes", m.classes(), e.classes);
  const std::uint32_t hv_bytes = m.config.dim / 8;
  if (e.row_bytes != 0 && (m.config.dim % 8 != 0 || hv_bytes % e.row_bytes != 0)) {
    diff.push_back(
        "dim=" + std::to_string(m.config.dim) + " is not a whole number of " +
        std::to_string(e.row_bytes) + "-byte rows" +
        (e.hardware ? " (SIMD=" + std::to_string(e.row_bytes / 4) + ")" : std::string()));
  }
  if (e.bank_bytes != 0 && hv_bytes > e.bank_bytes) {
    diff.push_back("a " + std::to_string(m.config.dim) + "-bit vector does not fit a " +
                   std::to_string(e.bank_bytes) + "-byte bank");
  }
  if (!diff.empty()) {
    std::string text = "model does not match: ";
    for (std::size_t i = 0; i < diff.size(); ++i) text += (i ? "; " : "") + diff[i];
    throw Error(Errc::ModelMismatch, text);
  }
}

namespace {

constexpr std::size_t kHeaderBytes = 64;
constexpr std::uint64_t kMaxPayload = 1ull << 30;
const char kMagic[8] = {'H', 'D', 'C', 'M', 'O', 'D', 'E', 'L'};

class Writer {
 public:
  void u8(std::uint8_t v) { b_.push_back(v); }
  void u16(std::uint16_t v) {
    for (int i = 0; i < 2; ++i) b_.push_back(static_cast<std::uint8_t>(v >> (8 * i)));
  }
  void u32(std::uint32_t v) {
    for (int i = 0; i < 4; ++i) b_.push_back(static_cast<std::uint8_t>(v >> (8 * i)));
  }
  void u64(std::uint64_t v) {
    for (int i = 0; i < 8; ++i) b_.push_back(static_cast<std::uint8_t>(v >> (8 * i)));
  }
  void f64(double v) {
    std::uint64_t bits = 0;
    std::memcpy(&bits, &v, sizeof bits);
    u64(bits);
  }
  void words(Span<const std::uint32_t> w) {
    for (std::uint32_t x : w) u32(x);
  }
  std::vector<std::uint8_t>& bytes() { return b_; }

 private:
  std::vector<std::uint8_t> b_;
};

class Reader {
 public:
  Reader(Span<const std::uint8_t> b, std::size_t pos) : b_(b), pos_(pos) {}
  std::uint32_t u32() {
    std::uint32_t v = 0;
    for (int i = 0; i < 4; ++i) v |= static_cast<std::uint32_t>(b_[pos_++]) << (8 * i);
    return v;
  }
  std::uint64_t u64() {
    std::uint64_t v = 0;
    for (int i = 0; i < 8; ++i) v |= static_cast<std::uint64_t>(b_[pos_++]) << (8 * i);
    return v;
  }
  double f64() {
    const std::uint64_t bits = u64();
    double v = 0;
    std::memcpy(&v, &bits, sizeof v);
    return v;
  }
  Hypervector hv(std::uint32_t dim) {
    std::vector<std::uint32_t> w(dim / 32);
    for (auto& x : w) x = u32();
    return Hypervector::from_words(dim, std::move(w));
  }

 private:
  Span<const std::uint8_t> b_;
  std::size_t pos_;
};

std::uint16_t get_u16(Span<const std::uint8_t> b, std::size_t off) {
  return static_cast<std::uint16_t>(b[off] | (b[off + 1] << 8));
}

std::uint32_t get_u32(Span<const std::uint8_t> b, std::size_t off) { return Reader(b, off).u32(); }

bool valid_cb(std::uint32_t cb) { return cb == 4 || cb == 8 || cb == 16 || cb == 32; }

std::uint64_t payload_size(std::uint32_t dim, std::uint32_t f, std::uint32_t l, std::uint32_t k) {
  const std::uint64_t h = dim / 32;
  return 16ull * f + 4ull * h * (static_cast<std::uint64_t>(f) + l + k) + 4ull * k;
}

constexpr std::uint32_t kMaxHeaderBytes = 65536;

// Everything that makes a model unusable; shared by serialize() and deserialize() so that the
// writer never produces a file the reader rejects. "" if the model is fine.
std::string usability_problem(const Model& m) {
  const EncoderConfig& c = m.config;
  if (c.dim == 0 || c.dim % 32 != 0)
    return "dim " + std::to_string(c.dim) + " is not a positive multiple of 32";
  if (!valid_cb(c.counter_bits))
    return "counter_bits " + std::to_string(c.counter_bits) + " is not 4, 8, 16 or 32";
  const std::uint64_t max_n = c.counter_bits >= 32 ? 0xFFFFFFFFull : (1ull << c.counter_bits) - 1;
  if (c.features == 0 || c.features > max_n) {
    return std::to_string(c.features) + " features do not fit a " + std::to_string(c.counter_bits) +
           "-bit CLIP operand (1 .. " + std::to_string(max_n) + ")";
  }
  if (c.levels == 0 || c.levels > c.dim / 2 + 1) {
    return std::to_string(c.levels) + " levels for dimension " + std::to_string(c.dim) + " (1 .. " +
           std::to_string(c.dim / 2 + 1) + ")";
  }
  if (m.prototypes.empty()) return "no classes";
  if (m.quant_lo.size() != c.features || m.quant_hi.size() != c.features ||
      m.base_vectors.size() != c.features || m.level_vectors.size() != c.levels ||
      m.class_counts.size() != m.prototypes.size()) {
    return "array sizes do not match the configuration";
  }
  if (payload_size(c.dim, c.features, c.levels, m.classes()) > kMaxPayload)
    return "payload larger than 1 GiB";
  for (const auto* list : {&m.base_vectors, &m.level_vectors, &m.prototypes}) {
    for (const Hypervector& h : *list) {
      if (h.dim() != c.dim) {
        return "vector of dimension " + std::to_string(h.dim()) + " in a " + std::to_string(c.dim) +
               "-bit model";
      }
    }
  }
  for (std::uint32_t f = 0; f < c.features; ++f) {
    const double lo = m.quant_lo[f], hi = m.quant_hi[f];
    if (!std::isfinite(lo) || !std::isfinite(hi) || !(hi > lo)) {
      return "quantiser range of feature " + std::to_string(f) + " is not finite with hi > lo";
    }
    if (!std::isfinite(hi - lo))
      return "quantiser range of feature " + std::to_string(f) + ": hi - lo overflows";
  }
  for (std::size_t k = 0; k < m.class_counts.size(); ++k) {
    if (m.class_counts[k] > max_n) {
      return "class " + std::to_string(k) + " has " + std::to_string(m.class_counts[k]) +
             " training samples; a " + std::to_string(c.counter_bits) +
             "-bit CLIP operand holds at most " + std::to_string(max_n);
    }
  }
  return "";
}

}  // namespace

std::vector<std::uint8_t> ModelFile::serialize(const Model& m) {
  const std::string problem = usability_problem(m);
  if (!problem.empty()) throw Error(Errc::InvalidArgument, "ModelFile: " + problem);
  const EncoderConfig& c = m.config;
  Writer payload;
  for (double v : m.quant_lo) payload.f64(v);
  for (double v : m.quant_hi) payload.f64(v);
  for (const auto* list : {&m.base_vectors, &m.level_vectors, &m.prototypes}) {
    for (const Hypervector& h : *list) payload.words(h.words());
  }
  for (std::uint32_t n : m.class_counts) payload.u32(n);
  std::vector<std::uint8_t>& p = payload.bytes();

  Writer w;
  for (char ch : kMagic) w.u8(static_cast<std::uint8_t>(ch));
  w.u16(kFormatMajor);
  w.u16(kFormatMinor);
  w.u32(kHeaderBytes);
  w.u32(c.dim);
  w.u32(c.counter_bits);
  w.u32(c.features);
  w.u32(c.levels);
  w.u32(m.classes());
  w.u32(m.trained_simd);
  w.u64(c.seed);
  w.u16(1);  // encoding: record
  w.u16(1);  // quantizer: uniform per feature
  w.u32(static_cast<std::uint32_t>(p.size()));
  w.u32(crc32(p));
  std::vector<std::uint8_t>& out = w.bytes();
  w.u32(crc32(Span<const std::uint8_t>(out.data(), out.size())));
  out.insert(out.end(), p.begin(), p.end());
  return out;
}

Model ModelFile::deserialize(Span<const std::uint8_t> b, const std::string& source) {
  const auto fail = [&](const std::string& what) {
    return Error(Errc::FileFormat, source + ": " + what);
  };
  if (b.size() < 16 || std::memcmp(b.data(), kMagic, sizeof kMagic) != 0) {
    throw fail("not an HDC model file (magic \"HDCMODEL\" missing)");
  }
  const std::uint16_t major = get_u16(b, 8), minor = get_u16(b, 10);
  if (major != kFormatMajor) {
    throw fail("model format " + std::to_string(major) + "." + std::to_string(minor) +
               " is not supported (this library reads 1.x)");
  }
  const std::uint32_t header = get_u32(b, 12);
  if (header < kHeaderBytes)
    throw fail("header of " + std::to_string(header) + " bytes (at least 64 expected)");
  if (b.size() < header)
    throw fail("truncated header (" + std::to_string(b.size()) + " of " + std::to_string(header) +
               " bytes)");
  if (get_u32(b, header - 4) != crc32(Span<const std::uint8_t>(b.data(), header - 4))) {
    throw Error(Errc::ChecksumMismatch, source + ": header CRC-32 mismatch (corrupted header)");
  }
  Reader r(b, 16);
  Model m;
  m.config.dim = r.u32();
  m.config.counter_bits = r.u32();
  m.config.features = r.u32();
  m.config.levels = r.u32();
  const std::uint32_t classes = r.u32();
  m.trained_simd = r.u32();
  m.config.seed = r.u64();
  const std::uint16_t encoding = get_u16(b, 48), quantizer = get_u16(b, 50);
  const std::uint32_t payload_bytes = get_u32(b, 52), payload_crc = get_u32(b, 56);
  const EncoderConfig& c = m.config;
  if (c.dim == 0 || c.dim % 32 != 0)
    throw fail("dim " + std::to_string(c.dim) + " is not a positive multiple of 32");
  if (!valid_cb(c.counter_bits))
    throw fail("counter_bits " + std::to_string(c.counter_bits) + " is not 4, 8, 16 or 32");
  if (c.features == 0 || c.levels == 0 || c.levels > c.dim / 2 + 1 || classes == 0) {
    throw fail("invalid features/levels/classes (" + std::to_string(c.features) + "/" +
               std::to_string(c.levels) + "/" + std::to_string(classes) + ")");
  }
  if (encoding != 1) throw fail("unknown encoding " + std::to_string(encoding));
  if (quantizer != 1) throw fail("unknown quantizer " + std::to_string(quantizer));
  const std::uint64_t expected = payload_size(c.dim, c.features, c.levels, classes);
  if (expected > kMaxPayload)
    throw fail("payload of " + std::to_string(expected) + " bytes is larger than 1 GiB");
  if (payload_bytes != expected) {
    throw fail("payload_bytes " + std::to_string(payload_bytes) +
               " inconsistent with the header (" + std::to_string(expected) + " expected)");
  }
  if (b.size() < header + expected)
    throw fail("truncated payload (" + std::to_string(b.size() - header) + " of " +
               std::to_string(expected) + " bytes)");
  if (b.size() > header + expected)
    throw fail(std::to_string(b.size() - header - expected) + " trailing bytes after the payload");
  if (payload_crc !=
      crc32(Span<const std::uint8_t>(b.data() + header, static_cast<std::size_t>(expected)))) {
    throw Error(Errc::ChecksumMismatch,
                source + ": payload CRC-32 mismatch (corrupted vectors or counts)");
  }
  Reader p(b, header);
  for (std::uint32_t f = 0; f < c.features; ++f) m.quant_lo.push_back(p.f64());
  for (std::uint32_t f = 0; f < c.features; ++f) m.quant_hi.push_back(p.f64());
  for (std::uint32_t f = 0; f < c.features; ++f) m.base_vectors.push_back(p.hv(c.dim));
  for (std::uint32_t l = 0; l < c.levels; ++l) m.level_vectors.push_back(p.hv(c.dim));
  for (std::uint32_t k = 0; k < classes; ++k) m.prototypes.push_back(p.hv(c.dim));
  for (std::uint32_t k = 0; k < classes; ++k) m.class_counts.push_back(p.u32());
  const std::string problem = usability_problem(m);
  if (!problem.empty()) throw fail(problem);
  return m;
}

void ModelFile::write(const std::string& path, const Model& model) {
  const std::vector<std::uint8_t> bytes = serialize(model);
  const std::string tmp = path + ".tmp." + std::to_string(::getpid());
  std::FILE* f = std::fopen(tmp.c_str(), "wb");
  if (f == nullptr) throw Error::system("cannot create model file " + tmp, errno);
  const bool ok = std::fwrite(bytes.data(), 1, bytes.size(), f) == bytes.size() &&
                  std::fflush(f) == 0 && ::fsync(::fileno(f)) == 0;
  const int err = errno;
  if (std::fclose(f) != 0 || !ok) {
    std::remove(tmp.c_str());
    throw Error::system("cannot write model file " + tmp, ok ? errno : err);
  }
  if (std::rename(tmp.c_str(), path.c_str()) != 0) {
    const int rerr = errno;
    std::remove(tmp.c_str());
    throw Error::system("cannot rename " + tmp + " to " + path, rerr);
  }
}

Model ModelFile::read(const std::string& path) {
  std::FILE* f = std::fopen(path.c_str(), "rb");
  if (f == nullptr) throw Error::system("cannot open model file " + path, errno);
  struct stat st {};
  if (::fstat(::fileno(f), &st) != 0) {
    const int err = errno;
    std::fclose(f);
    throw Error::system("cannot stat model file " + path, err);
  }
  const std::uint64_t cap = kMaxHeaderBytes + kMaxPayload;
  if (static_cast<std::uint64_t>(st.st_size) > cap) {
    std::fclose(f);
    throw Error(Errc::FileFormat, path + ": file of " + std::to_string(st.st_size) +
                                      " bytes is larger than any valid model (at most " +
                                      std::to_string(cap) + ")");
  }
  std::vector<std::uint8_t> bytes;
  bytes.reserve(static_cast<std::size_t>(st.st_size));
  std::uint8_t buf[65536];
  std::size_t n = 0;
  while ((n = std::fread(buf, 1, sizeof buf, f)) > 0) bytes.insert(bytes.end(), buf, buf + n);
  const bool error = std::ferror(f) != 0;
  const int err = errno;
  std::fclose(f);
  if (error) throw Error::system("cannot read model file " + path, err);
  return deserialize(bytes, path);
}

}  // namespace hdc
