// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
/// @file
/// Optional log callback. The library never prints; objects that log take a LogSink.
#ifndef HDC_LOG_HPP
#define HDC_LOG_HPP

#include <functional>
#include <string_view>

namespace hdc {

/// Severity of a log message.
enum class LogLevel { Debug, Info, Warning };

/// Receives log messages. An empty sink (the default everywhere) discards them.
using LogSink = std::function<void(LogLevel, std::string_view)>;

}  // namespace hdc

#endif
