// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Scratchpad planning (spec section 8, plan D7): places arrays in the banks, splitting large ones
/// over several banks, so that the operands read together are in different banks and no regions
/// overlap. The search is exact: a plan fails only if no layout exists (or the node budget runs
/// out, reported distinctly), and the error says which arrays do not fit and by how much.
#ifndef HDC_SPM_LAYOUT_HPP
#define HDC_SPM_LAYOUT_HPP

#include <cstdint>
#include <string>
#include <utility>
#include <vector>

#include "hdc/hardware.hpp"

namespace hdc {

/// Banks, bank size and row size of the scratchpad.
struct SpmGeometry {
  std::uint32_t banks = 0;
  std::uint32_t bank_bytes = 0;  ///< 2^addr_width
  std::uint32_t row_bytes = 0;   ///< 4 * SIMD
  std::uint32_t addr_width = 0;
  static SpmGeometry from(const HardwareInfo& info);
};

/// An array to place: `count` elements of `element_bytes` (a multiple of the row).
struct SpmRequest {
  std::string name;
  std::uint32_t element_bytes = 0;
  std::uint32_t count = 0;
  bool splittable = false;  ///< elements may be spread over several banks
};

/// Elements [first, first + count) of an array, contiguous in one bank from `base`.
struct SpmSegment {
  std::uint32_t bank = 0;
  SpmAddr base;
  std::uint32_t first = 0;
  std::uint32_t count = 0;
};

/// A placed array: its segments in bank order, covering the elements in order.
struct SpmArray {
  std::string name;
  std::uint32_t element_bytes = 0;
  std::uint32_t count = 0;
  std::vector<SpmSegment> segments;
  /// Address of element i. @throws hdc::Error (OutOfRange) if i >= count.
  SpmAddr element(std::uint32_t i) const;
  std::uint32_t total_bytes() const noexcept { return element_bytes * count; }
  /// Banks holding elements of the array, ascending.
  std::vector<std::uint32_t> banks() const;
};

/// Search (plan D7): non-splittable arrays first (each tried in every allowed bank), then the
/// splittable ones; every splittable array except the last enumerates its element counts over the
/// allowed banks, the last one is decided in closed form. Interchangeable banks (same free space,
/// same arrays) are explored once. Nodes are bounded by
///     B^(non-splittable arrays) * prod over splittable arrays but the last of C(count + B - 1, B -
///     1) * B
/// and in practice far fewer (necessary conditions prune at every node): 11 nodes for Iris, ISOLET
/// and UCI HAR on the Zybo configuration. `node_budget` stops pathological searches with a
/// distinct "not proven infeasible" error.
class SpmLayout {
 public:
  /// Plans the layout (plan D7). @param separate pairs of arrays that must never share a bank.
  /// @param node_budget bound of the exact search.
  /// @throws hdc::Error (InvalidArgument) malformed geometry or requests (element not a multiple
  /// of the row, count 0, duplicate or unknown names), (LayoutDoesNotFit) no layout exists — the
  /// message names every array that does not fit and by how many bytes — or the budget ran out,
  /// (Internal) an invariant of the search was violated (a bug of the planner, never expected).
  static SpmLayout plan(const SpmGeometry& geometry, const std::vector<SpmRequest>& requests,
                        const std::vector<std::pair<std::string, std::string>>& separate,
                        std::uint64_t node_budget = 10000000);

  const SpmGeometry& geometry() const noexcept { return geometry_; }
  /// Arrays in request order.
  const std::vector<SpmArray>& arrays() const noexcept { return arrays_; }
  const std::vector<std::pair<std::string, std::string>>& separations() const noexcept {
    return separations_;
  }
  /// @throws hdc::Error (InvalidArgument) for an unknown name.
  const SpmArray& array(const std::string& name) const;
  std::uint32_t used_bytes(std::uint32_t bank) const;
  /// Nodes visited by the search (complexity check).
  std::uint64_t search_nodes() const noexcept { return nodes_; }
  /// Human-readable table: one line per segment and the use of every bank.
  std::string describe() const;

 private:
  SpmGeometry geometry_;
  std::vector<SpmArray> arrays_;
  std::vector<std::pair<std::string, std::string>> separations_;
  std::uint64_t nodes_ = 0;
};

/// Shape of an encoder/classifier problem.
struct ModelShape {
  std::uint32_t dim = 0, counter_bits = 0, features = 0, levels = 0, classes = 0;
  bool training = true;  ///< false: no class counters (inference only)
};

/// The arrays of the record encoder and the classifier (plan D7 table), planned on a geometry.
class ModelSpmLayout {
 public:
  /// @throws hdc::Error (InvalidArgument) bad shape or dimension not a whole number of rows,
  /// (LayoutDoesNotFit).
  static ModelSpmLayout plan(const SpmGeometry& geometry, const ModelShape& shape);

  const SpmLayout& layout() const noexcept { return layout_; }
  const ModelShape& shape() const noexcept { return shape_; }
  const SpmArray& base_vectors() const { return layout_.array("base_vectors"); }
  const SpmArray& level_vectors() const { return layout_.array("level_vectors"); }
  const SpmArray& bind_tmp() const { return layout_.array("bind_tmp"); }
  const SpmArray& accumulator() const { return layout_.array("accumulator"); }
  const SpmArray& zero_counters() const { return layout_.array("zero_counters"); }
  const SpmArray& query() const { return layout_.array("query"); }
  /// @throws hdc::Error (InvalidArgument) if the layout is for inference only.
  const SpmArray& class_counters() const;
  const SpmArray& prototypes() const { return layout_.array("prototypes"); }
  const SpmArray& distances() const { return layout_.array("distances"); }
  const SpmArray& search_result() const { return layout_.array("search_result"); }

 private:
  ModelSpmLayout(SpmLayout layout, ModelShape shape) : layout_(std::move(layout)), shape_(shape) {}
  SpmLayout layout_;
  ModelShape shape_;
};

}  // namespace hdc

#endif
