# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Persistent xsdb session driven through a pipe.

Every command is wrapped in ``catch`` and followed by an end marker, so the
caller gets the Tcl result or the Tcl error of exactly that command. A command
that does not answer within its timeout kills the session (the caller then
recovers with a fresh session and ``rst -system``).
"""

from __future__ import annotations

import os
import queue
import signal
import subprocess
import threading
import time
from typing import List, Optional


class XsdbError(RuntimeError):
    """A Tcl command returned an error."""


class XsdbTimeout(RuntimeError):
    """xsdb did not answer in time; the session has been killed."""


class XsdbSession:
    def __init__(self, xsdb_path: str, log_path: Optional[str] = None) -> None:
        self.xsdb_path = xsdb_path
        self.log_path = log_path
        self._proc = None  # type: Optional[subprocess.Popen]
        self._lines = queue.Queue()  # type: queue.Queue
        self._counter = 0
        self._log = open(log_path, "a", encoding="utf-8") if log_path else None
        self.start()

    # -- process management ---------------------------------------------------------------
    def start(self) -> None:
        env = dict(os.environ)
        self._proc = subprocess.Popen(
            [self.xsdb_path, "-interactive"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, universal_newlines=True, bufsize=1, env=env,
            start_new_session=True)       # own process group: kill() reaches rdi_xsdb too
        t = threading.Thread(target=self._reader, args=(self._proc,), daemon=True)
        t.start()
        self.eval("puts ready", timeout=60)

    def _reader(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            self._lines.put(line.rstrip("\n"))
        self._lines.put(None)

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def kill(self) -> None:
        if self._proc is not None:
            try:
                # xsdb is a shell wrapper around rdi_xsdb: killing only the wrapper left the
                # real debugger running, attached to hw_server, after every recovery
                os.killpg(self._proc.pid, signal.SIGKILL)
            except (OSError, ProcessLookupError):
                pass
            try:
                self._proc.kill()
                self._proc.wait(timeout=10)
            except Exception:  # noqa: BLE001 - best effort
                pass
        self._proc = None
        self._lines = queue.Queue()

    def close(self) -> None:
        if self.alive():
            try:
                self.eval("catch {disconnect}", timeout=10)
                assert self._proc is not None and self._proc.stdin is not None
                self._proc.stdin.write("exit\n")
                self._proc.stdin.flush()
                self._proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                self.kill()
        self._proc = None
        if self._log:
            self._log.close()
            self._log = None

    def _logw(self, text: str) -> None:
        if self._log:
            self._log.write(text + "\n")
            self._log.flush()

    # -- commands ---------------------------------------------------------------------------
    def eval(self, cmd: str, timeout: float = 30.0) -> str:
        """Run one Tcl command (braces must be balanced) and return its result."""
        if not self.alive():
            raise XsdbTimeout("xsdb is not running")
        self._counter += 1
        tag = "@@%d" % self._counter
        wrapped = ("if {[catch {%s} __r]} {puts \"%sE [string map {\\n \\x01} $__r]\"} "
                   "else {puts \"%sO [string map {\\n \\x01} $__r]\"}\n" % (cmd, tag, tag))
        self._logw("> " + cmd)
        assert self._proc is not None and self._proc.stdin is not None
        try:
            self._proc.stdin.write(wrapped)
            self._proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            self.kill()
            raise XsdbTimeout("xsdb pipe broken: %s" % exc) from exc
        deadline = time.monotonic() + timeout
        other = []  # type: List[str]
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                self._logw("! timeout after %.1f s: %s" % (timeout, cmd))
                self.kill()
                raise XsdbTimeout("xsdb command timed out after %.1f s: %s" % (timeout, cmd))
            try:
                line = self._lines.get(timeout=min(left, 1.0))
            except queue.Empty:
                continue
            if line is None:
                self.kill()
                raise XsdbTimeout("xsdb exited during: %s" % cmd)
            pos = line.find(tag)
            if pos >= 0 and line[pos + len(tag):pos + len(tag) + 1] in ("E", "O"):
                kind = line[pos + len(tag)]
                text = line[pos + len(tag) + 2:].replace("\x01", "\n")
                if pos > 0:
                    other.append(line[:pos])
                for o in other:
                    self._logw("  " + o)
                self._logw(("< ERR " if kind == "E" else "< ") + text[:2000])
                if kind == "E":
                    raise XsdbError("%s -> %s" % (cmd, text))
                return text
            other.append(line)
