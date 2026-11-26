// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
#include "hdc/spm_layout.hpp"

#include <algorithm>
#include <map>
#include <numeric>
#include <set>
#include <sstream>

#include "hdc/error.hpp"

namespace hdc {

SpmGeometry SpmGeometry::from(const HardwareInfo& info) {
  return SpmGeometry{info.spm_num, info.bank_bytes(), info.row_bytes(), info.addr_width};
}

SpmAddr SpmArray::element(std::uint32_t i) const {
  for (const SpmSegment& s : segments) {
    if (i >= s.first && i - s.first < s.count) return s.base + (i - s.first) * element_bytes;
  }
  throw Error(Errc::OutOfRange, name + ": element " + std::to_string(i) + " outside [0, " +
                                    std::to_string(count) + ")");
}

std::vector<std::uint32_t> SpmArray::banks() const {
  std::vector<std::uint32_t> out;
  for (const SpmSegment& s : segments) {
    if (std::find(out.begin(), out.end(), s.bank) == out.end()) out.push_back(s.bank);
  }
  std::sort(out.begin(), out.end());
  return out;
}

namespace {

std::string list(const std::vector<std::string>& items, const char* sep) {
  std::string out;
  for (const std::string& s : items) {
    if (!out.empty()) out += sep;
    out += s;
  }
  return out;
}

std::string bank_list(const std::vector<std::uint32_t>& banks) {
  std::vector<std::string> s;
  for (std::uint32_t b : banks) s.push_back(std::to_string(b));
  return "[" + list(s, ", ") + "]";
}

// Exact depth-first search of plan D7.
class Planner {
 public:
  Planner(const SpmGeometry& g, const std::vector<SpmRequest>& req,
          const std::vector<std::vector<bool>>& sep, std::uint64_t budget)
      : g_(g),
        req_(req),
        sep_(sep),
        budget_(budget),
        free_(g.banks, g.bank_bytes),
        present_(g.banks, std::vector<bool>(req.size(), false)),
        counts_(req.size(), std::vector<std::uint32_t>(g.banks, 0)),
        placed_(req.size(), false) {
    // non-splittable arrays first (total size descending), then the splittable ones (count
    // ascending): the last splittable array is decided in closed form.
    std::vector<std::size_t> fixed, split;
    for (std::size_t i = 0; i < req.size(); ++i) (req[i].splittable ? split : fixed).push_back(i);
    std::stable_sort(fixed.begin(), fixed.end(),
                     [&](std::size_t a, std::size_t b) { return total(a) > total(b); });
    std::stable_sort(split.begin(), split.end(),
                     [&](std::size_t a, std::size_t b) { return req[a].count < req[b].count; });
    order_ = fixed;
    order_.insert(order_.end(), split.begin(), split.end());
  }

  bool run() { return dfs(0); }
  std::uint64_t nodes() const { return nodes_; }
  const std::vector<std::vector<std::uint32_t>>& counts() const { return counts_; }
  std::string failure() const { return list(best_failure_, "; "); }

 private:
  std::uint64_t total(std::size_t i) const {
    return static_cast<std::uint64_t>(req_[i].element_bytes) * req_[i].count;
  }

  std::vector<std::uint32_t> allowed(std::size_t i) const {
    std::vector<std::uint32_t> out;
    for (std::uint32_t b = 0; b < g_.banks; ++b) {
      bool ok = true;
      for (std::size_t j = 0; j < req_.size() && ok; ++j) ok = !(sep_[i][j] && present_[b][j]);
      if (ok) out.push_back(b);
    }
    return out;
  }

  std::uint64_t capacity(std::size_t i, const std::vector<std::uint32_t>& banks) const {
    std::uint64_t cap = 0;
    for (std::uint32_t b : banks) {
      cap = req_[i].splittable ? cap + (free_[b] / req_[i].element_bytes) * req_[i].element_bytes
                               : std::max<std::uint64_t>(cap, free_[b]);
    }
    return cap;
  }

  void place(std::size_t i, const std::vector<std::uint32_t>& counts) {
    for (std::uint32_t b = 0; b < g_.banks; ++b) {
      counts_[i][b] = counts[b];
      if (counts[b] > 0) {
        free_[b] -= static_cast<std::uint64_t>(counts[b]) * req_[i].element_bytes;
        present_[b][i] = true;
      }
    }
    placed_[i] = true;
  }

  void unplace(std::size_t i) {
    for (std::uint32_t b = 0; b < g_.banks; ++b) {
      free_[b] += static_cast<std::uint64_t>(counts_[i][b]) * req_[i].element_bytes;
      counts_[i][b] = 0;
      present_[b][i] = false;
    }
    placed_[i] = false;
  }

  // Necessary conditions for the arrays not placed yet.
  bool feasible(std::size_t k) const {
    std::uint64_t need = 0;
    const std::uint64_t have = std::accumulate(free_.begin(), free_.end(), std::uint64_t{0});
    for (std::size_t q = k; q < order_.size(); ++q) {
      const std::size_t i = order_[q];
      need += total(i);
      if (capacity(i, allowed(i)) < total(i)) return false;
    }
    return need <= have;
  }

  void record_failure() {
    std::uint64_t placed_bytes = 0;
    for (std::size_t i = 0; i < req_.size(); ++i) placed_bytes += placed_[i] ? total(i) : 0;
    if (have_failure_ && placed_bytes <= best_placed_) return;
    have_failure_ = true;
    best_placed_ = placed_bytes;
    best_failure_.clear();
    for (std::size_t i = 0; i < req_.size(); ++i) {
      if (placed_[i]) continue;
      const std::vector<std::uint32_t> ok = allowed(i);
      const std::uint64_t cap = capacity(i, ok);
      if (cap >= total(i)) continue;  // fits on its own: not a culprit
      std::ostringstream os;
      os << req_[i].name << ": needs " << total(i) << " B"
         << (req_[i].splittable ? "" : " in one bank") << ", " << cap << " B free in allowed banks "
         << bank_list(ok);
      std::vector<std::string> excluded;
      for (std::uint32_t b = 0; b < g_.banks; ++b) {
        if (std::find(ok.begin(), ok.end(), b) != ok.end()) continue;
        std::vector<std::string> by;
        for (std::size_t j = 0; j < req_.size(); ++j) {
          if (sep_[i][j] && present_[b][j]) by.push_back(req_[j].name);
        }
        excluded.push_back("bank " + std::to_string(b) + " excluded by " + list(by, ", "));
      }
      if (!excluded.empty()) os << " (" << list(excluded, "; ") << ")";
      os << ", short by " << (total(i) - cap) << " B";
      best_failure_.push_back(os.str());
    }
    // Invariant: a new best failure always lists at least one array that is short.
    //  - After the total-capacity precheck of SpmLayout::plan() (the `total > capacity` test below,
    //    "needs ... B in total"), the bytes still to place never exceed the
    //    free bytes (each placement subtracts the same amount from both), so feasible() fails only
    //    because some array's capacity in its allowed banks is below its size.
    //  - A node whose feasible() passes always tries at least one child (an allowed bank or count
    //    vector exists by the capacity condition, also under the symmetry breaking), and that child
    //    has strictly more placed bytes; so a node failing after its children never becomes the new
    //    best, and the new best is always a node where feasible() failed.
    //  - The root is covered by the prechecks of SpmLayout::plan(): oversized arrays, one bank with
    //    separations ("with one bank these arrays cannot be kept in different banks") and the
    //    total.
    if (best_failure_.empty()) {
      throw Error(
          Errc::Internal,
          "scratchpad layout: internal error: the search failed while every remaining array "
          "fits on its own (invariant 'bytes to place <= free bytes' violated)");
    }
  }

  // Two banks are interchangeable if they have the same free space and hold the same arrays: the
  // rest of the search cannot tell them apart, so only one ordering of them is explored.
  bool same_bank(std::uint32_t a, std::uint32_t b) const {
    return free_[a] == free_[b] && present_[a] == present_[b];
  }

  // twin[pos] = the previous position whose bank is interchangeable with banks[pos], or -1.
  std::vector<long> twins(const std::vector<std::uint32_t>& banks) const {
    std::vector<long> twin(banks.size(), -1);
    for (std::size_t pos = 0; pos < banks.size(); ++pos) {
      for (std::size_t q = pos; q-- > 0;) {
        if (same_bank(banks[q], banks[pos])) {
          twin[pos] = static_cast<long>(q);
          break;
        }
      }
    }
    return twin;
  }

  // Enumerates the element counts of splittable array i over `banks` (lexicographically
  // decreasing), then recurses on k + 1.
  bool enumerate(std::size_t k, std::size_t i, const std::vector<std::uint32_t>& banks,
                 const std::vector<long>& twin, std::size_t pos, std::uint32_t left,
                 std::vector<std::uint32_t>& counts) {
    if (left == 0) {
      place(i, counts);
      if (dfs(k + 1)) return true;
      unplace(i);
      return false;
    }
    if (pos == banks.size()) return false;
    const std::uint32_t e = req_[i].element_bytes;
    std::uint64_t later = 0;
    for (std::size_t q = pos + 1; q < banks.size(); ++q) later += free_[banks[q]] / e;
    const std::uint32_t b = banks[pos];
    std::uint32_t here = static_cast<std::uint32_t>(std::min<std::uint64_t>(left, free_[b] / e));
    if (twin[pos] >= 0) {
      // symmetry breaking: counts non-increasing over interchangeable banks
      here = std::min(here, counts[banks[static_cast<std::size_t>(twin[pos])]]);
    }
    for (std::uint32_t take = here + 1; take-- > 0;) {
      if (left - take > later) break;  // the remaining banks cannot hold the rest
      counts[b] = take;
      if (enumerate(k, i, banks, twin, pos + 1, left - take, counts)) return true;
      counts[b] = 0;
    }
    return false;
  }

  bool dfs(std::size_t k) {
    if (++nodes_ > budget_) {
      throw Error(Errc::LayoutDoesNotFit, "scratchpad layout: search limit reached (" +
                                              std::to_string(budget_) +
                                              " nodes): not proven infeasible");
    }
    if (k == order_.size()) return true;
    if (!feasible(k)) {
      record_failure();
      return false;
    }
    const std::size_t i = order_[k];
    const std::vector<std::uint32_t> banks = allowed(i);
    std::vector<std::uint32_t> counts(g_.banks, 0);
    if (!req_[i].splittable) {
      std::vector<std::uint32_t> tried;
      for (std::uint32_t b : banks) {
        if (free_[b] < total(i)) continue;
        // symmetry breaking: one representative of interchangeable banks
        if (std::any_of(tried.begin(), tried.end(),
                        [&](std::uint32_t t) { return same_bank(t, b); }))
          continue;
        tried.push_back(b);
        counts.assign(g_.banks, 0);
        counts[b] = req_[i].count;
        place(i, counts);
        if (dfs(k + 1)) return true;
        unplace(i);
      }
    } else if (k + 1 == order_.size()) {
      // last array: fill the allowed banks in order (feasible() proved the capacity)
      std::uint32_t left = req_[i].count;
      for (std::uint32_t b : banks) {
        const std::uint32_t take = static_cast<std::uint32_t>(
            std::min<std::uint64_t>(left, free_[b] / req_[i].element_bytes));
        counts[b] = take;
        left -= take;
      }
      if (left == 0) {
        place(i, counts);
        if (dfs(k + 1)) return true;
        unplace(i);
      }
    } else if (enumerate(k, i, banks, twins(banks), 0, req_[i].count, counts)) {
      return true;
    }
    record_failure();
    return false;
  }

  const SpmGeometry& g_;
  const std::vector<SpmRequest>& req_;
  const std::vector<std::vector<bool>>& sep_;
  std::uint64_t budget_;
  std::uint64_t nodes_ = 0;
  std::vector<std::uint64_t> free_;
  std::vector<std::vector<bool>> present_;
  std::vector<std::vector<std::uint32_t>> counts_;
  std::vector<bool> placed_;
  std::vector<std::size_t> order_;
  std::uint64_t best_placed_ = 0;
  bool have_failure_ = false;
  std::vector<std::string> best_failure_;
};

std::string geometry_text(const SpmGeometry& g) {
  return std::to_string(g.banks) + " banks x " + std::to_string(g.bank_bytes) + " B";
}

}  // namespace

SpmLayout SpmLayout::plan(const SpmGeometry& g, const std::vector<SpmRequest>& requests,
                          const std::vector<std::pair<std::string, std::string>>& separate,
                          std::uint64_t node_budget) {
  if (g.banks == 0 || g.row_bytes == 0 || g.addr_width >= 32 ||
      g.bank_bytes != (1u << g.addr_width) || g.bank_bytes % g.row_bytes != 0) {
    throw Error(Errc::InvalidArgument, "scratchpad layout: invalid geometry (" + geometry_text(g) +
                                           ", row " + std::to_string(g.row_bytes) +
                                           " B, ADDR_WIDTH " + std::to_string(g.addr_width) + ")");
  }
  std::map<std::string, std::size_t> index;
  for (std::size_t i = 0; i < requests.size(); ++i) {
    const SpmRequest& r = requests[i];
    if (r.name.empty() || !index.emplace(r.name, i).second) {
      throw Error(Errc::InvalidArgument,
                  "scratchpad layout: empty or duplicate array name '" + r.name + "'");
    }
    if (r.element_bytes == 0 || r.element_bytes % g.row_bytes != 0 || r.count == 0) {
      throw Error(Errc::InvalidArgument, "scratchpad layout: " + r.name + ": " +
                                             std::to_string(r.count) + " elements of " +
                                             std::to_string(r.element_bytes) +
                                             " B (need count >= 1 and a multiple of the " +
                                             std::to_string(g.row_bytes) + "-byte row)");
    }
  }
  std::vector<std::vector<bool>> sep(requests.size(), std::vector<bool>(requests.size(), false));
  for (const auto& p : separate) {
    const auto a = index.find(p.first), b = index.find(p.second);
    if (a == index.end() || b == index.end() || a->second == b->second) {
      throw Error(Errc::InvalidArgument,
                  "scratchpad layout: bad separation " + p.first + " / " + p.second);
    }
    sep[a->second][b->second] = sep[b->second][a->second] = true;
  }
  // preliminary checks: every culprit is listed
  std::vector<std::string> oversized;
  std::uint64_t total = 0;
  for (const SpmRequest& r : requests) {
    const std::uint64_t bytes = static_cast<std::uint64_t>(r.element_bytes) * r.count;
    total += bytes;
    if (r.element_bytes > g.bank_bytes) {
      oversized.push_back(r.name + ": an element of " + std::to_string(r.element_bytes) +
                          " B is larger than a bank (" + std::to_string(g.bank_bytes) + " B)");
    } else if (!r.splittable && bytes > g.bank_bytes) {
      oversized.push_back(r.name + ": " + std::to_string(bytes) + " B in one piece, a bank holds " +
                          std::to_string(g.bank_bytes) + " B (short by " +
                          std::to_string(bytes - g.bank_bytes) + " B)");
    }
  }
  if (!oversized.empty()) {
    throw Error(Errc::LayoutDoesNotFit, "scratchpad layout does not fit (" + geometry_text(g) +
                                            "): " + list(oversized, "; "));
  }
  if (g.banks == 1 && !separate.empty()) {
    std::vector<std::string> pairs;
    for (const auto& p : separate) pairs.push_back(p.first + " / " + p.second);
    throw Error(Errc::LayoutDoesNotFit,
                "scratchpad layout does not fit (" + geometry_text(g) +
                    "): with one bank these arrays cannot be kept in different banks: " +
                    list(pairs, ", "));
  }
  const std::uint64_t capacity = static_cast<std::uint64_t>(g.banks) * g.bank_bytes;
  if (total > capacity) {
    std::vector<std::size_t> by_size(requests.size());
    std::iota(by_size.begin(), by_size.end(), std::size_t{0});
    std::stable_sort(by_size.begin(), by_size.end(), [&](std::size_t a, std::size_t b) {
      return static_cast<std::uint64_t>(requests[a].element_bytes) * requests[a].count >
             static_cast<std::uint64_t>(requests[b].element_bytes) * requests[b].count;
    });
    std::vector<std::string> sizes;
    for (std::size_t i : by_size) {
      sizes.push_back(requests[i].name + " " +
                      std::to_string(static_cast<std::uint64_t>(requests[i].element_bytes) *
                                     requests[i].count) +
                      " B");
    }
    throw Error(Errc::LayoutDoesNotFit,
                "scratchpad layout does not fit: needs " + std::to_string(total) +
                    " B in total, the scratchpad has " + geometry_text(g) + " = " +
                    std::to_string(capacity) + " B (short by " + std::to_string(total - capacity) +
                    " B); arrays: " + list(sizes, ", "));
  }
  Planner planner(g, requests, sep, node_budget);
  if (!planner.run()) {
    throw Error(Errc::LayoutDoesNotFit,
                "scratchpad layout does not fit (" + geometry_text(g) + "): " + planner.failure());
  }
  SpmLayout layout;
  layout.geometry_ = g;
  layout.separations_ = separate;
  layout.nodes_ = planner.nodes();
  std::vector<std::uint32_t> offset(g.banks, 0);
  for (std::size_t i = 0; i < requests.size(); ++i) {
    SpmArray a;
    a.name = requests[i].name;
    a.element_bytes = requests[i].element_bytes;
    a.count = requests[i].count;
    std::uint32_t first = 0;
    for (std::uint32_t b = 0; b < g.banks; ++b) {
      const std::uint32_t n = planner.counts()[i][b];
      if (n == 0) continue;
      a.segments.push_back(SpmSegment{b, SpmAddr::at(b, offset[b], g.addr_width), first, n});
      offset[b] += n * a.element_bytes;
      first += n;
    }
    layout.arrays_.push_back(std::move(a));
  }
  return layout;
}

const SpmArray& SpmLayout::array(const std::string& name) const {
  for (const SpmArray& a : arrays_) {
    if (a.name == name) return a;
  }
  throw Error(Errc::InvalidArgument, "scratchpad layout: no array named '" + name + "'");
}

std::uint32_t SpmLayout::used_bytes(std::uint32_t bank) const {
  std::uint32_t used = 0;
  for (const SpmArray& a : arrays_) {
    for (const SpmSegment& s : a.segments) used += s.bank == bank ? s.count * a.element_bytes : 0;
  }
  return used;
}

std::string SpmLayout::describe() const {
  std::ostringstream os;
  os << "scratchpad: " << geometry_text(geometry_) << ", row " << geometry_.row_bytes << " B\n";
  for (const SpmArray& a : arrays_) {
    for (const SpmSegment& s : a.segments) {
      os << "  " << a.name << "[" << s.first << ".." << (s.first + s.count - 1) << "]  bank "
         << s.bank << "  0x" << std::hex << s.base.value() << std::dec << "  "
         << s.count * a.element_bytes << " B\n";
    }
  }
  for (std::uint32_t b = 0; b < geometry_.banks; ++b) {
    os << "  bank " << b << ": " << used_bytes(b) << " / " << geometry_.bank_bytes << " B used\n";
  }
  return os.str();
}

ModelSpmLayout ModelSpmLayout::plan(const SpmGeometry& geometry, const ModelShape& s) {
  const bool cb_ok =
      s.counter_bits == 4 || s.counter_bits == 8 || s.counter_bits == 16 || s.counter_bits == 32;
  if (s.dim == 0 || s.dim % 32 != 0 || !cb_ok || s.features == 0 || s.levels == 0 ||
      s.classes == 0) {
    throw Error(Errc::InvalidArgument, "model layout: invalid shape (D=" + std::to_string(s.dim) +
                                           ", CB=" + std::to_string(s.counter_bits) + ", " +
                                           std::to_string(s.features) + " features, " +
                                           std::to_string(s.levels) + " levels, " +
                                           std::to_string(s.classes) + " classes)");
  }
  const std::uint32_t hv = s.dim / 8;
  const std::uint64_t cv64 = static_cast<std::uint64_t>(hv) * s.counter_bits;
  if (cv64 > 0xFFFFFFFFull) {
    throw Error(Errc::InvalidArgument, "model layout: a counter block of " + std::to_string(cv64) +
                                           " B (D=" + std::to_string(s.dim) +
                                           ", CB=" + std::to_string(s.counter_bits) +
                                           ") exceeds 32-bit addressing");
  }
  const auto cv = static_cast<std::uint32_t>(cv64);
  const std::uint32_t row = geometry.row_bytes;
  if (row == 0 || hv % row != 0) {
    throw Error(Errc::InvalidArgument, "model layout: dimension " + std::to_string(s.dim) +
                                           " is not a whole number of " + std::to_string(row) +
                                           "-byte rows");
  }
  std::vector<SpmRequest> r{{"base_vectors", hv, s.features, true},
                            {"level_vectors", hv, s.levels, false},
                            {"bind_tmp", hv, 1, false},
                            {"accumulator", cv, 1, false},
                            {"zero_counters", cv, 1, false},
                            {"query", hv, 1, false}};
  if (s.training) r.push_back({"class_counters", cv, s.classes, true});
  r.push_back({"prototypes", hv, s.classes, false});
  r.push_back({"distances", row, s.classes, false});
  r.push_back({"search_result", row, 1, false});
  std::vector<std::pair<std::string, std::string>> sep{{"base_vectors", "level_vectors"},
                                                       {"bind_tmp", "accumulator"},
                                                       {"bind_tmp", "zero_counters"},
                                                       {"query", "prototypes"}};
  if (s.training) sep.emplace_back("query", "class_counters");
  return ModelSpmLayout(SpmLayout::plan(geometry, r, sep), s);
}

const SpmArray& ModelSpmLayout::class_counters() const {
  if (!shape_.training) {
    throw Error(Errc::InvalidArgument,
                "model layout: class_counters exist only in a training layout");
  }
  return layout_.array("class_counters");
}

}  // namespace hdc
