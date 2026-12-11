// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Umbrella header: includes every public header of the hdc library (hdc/sim/ is a separate
/// target).
#ifndef HDC_HDC_HPP
#define HDC_HDC_HPP

#include "hdc/accelerator.hpp"
#include "hdc/classifier.hpp"
#include "hdc/crc32.hpp"
#include "hdc/dataset.hpp"
#include "hdc/encoder.hpp"
#include "hdc/error.hpp"
#include "hdc/hardware.hpp"
#include "hdc/hw/barrier.hpp"
#include "hdc/hw/clock.hpp"
#include "hdc/hw/dma.hpp"
#include "hdc/hw/memory.hpp"
#include "hdc/hw/platform.hpp"
#include "hdc/hw/register_bus.hpp"
#include "hdc/hypervector.hpp"
#include "hdc/isa.hpp"
#include "hdc/log.hpp"
#include "hdc/model_file.hpp"
#include "hdc/ops.hpp"
#include "hdc/regmap.hpp"
#include "hdc/rng.hpp"
#include "hdc/span.hpp"
#include "hdc/spm_layout.hpp"
#include "hdc/version.hpp"

#endif
