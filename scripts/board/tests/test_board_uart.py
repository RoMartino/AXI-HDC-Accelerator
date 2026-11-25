#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Tests of board_uart.py against a fake PetaLinux console on a pseudo-terminal.

The fake board sits on the master side of a pty and emulates: echo of typed
characters, getty login, the forced password change of the first login, a
bash prompt, the framed commands sent by `run`, `exit`. No hardware needed.
"""
import io
import os
import re
import select
import sys
import tempfile
import threading
import time
import tty
import unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import board_uart  # noqa: E402

PROMPT = b"ZYNQ_HDC_HW_ACCL_V2:~$ "
LOGIN = b"ZYNQ_HDC_HW_ACCL_V2 login: "
FRAMED = re.compile(r"""^printf '\\n%s%s\\n' "__V1B_" "(\w+)__"; \( (.*) \); printf '\\n%s%s:%s\\n' "__V1E_" "\1__" "\$\?"$""")


class FakeBoard(threading.Thread):
    def __init__(self, fd, state="login", password="s3cret", pwchange=False, banner=b""):
        threading.Thread.__init__(self)
        self.daemon = True
        self.fd = fd
        self.state = state
        self.password = password
        self.pwchange = pwchange
        self.keys = []
        self.received = b""
        self.stop = False
        self.line = b""
        self.banner = banner  # sent 0.3 s after start: pyserial flushes input on open

    def out(self, data):
        os.write(self.fd, data)

    def run(self):
        t0 = time.time()
        while not self.stop:
            if self.banner and time.time() - t0 > 0.3:
                self.out(self.banner)
                self.banner = b""
            if self.state == "uboot" and time.time() - t0 > 0.4:  # countdown keeps printing
                self.out(b"\rHit any key to stop autoboot:  2 ")
                t0 = time.time()
            r, _, _ = select.select([self.fd], [], [], 0.05)
            if not r:
                continue
            try:
                data = os.read(self.fd, 4096)
            except OSError:
                return
            self.received += data
            for ch in data:
                c = bytes([ch])
                if c in (b"\r", b"\n"):
                    self.out(b"\r\n")
                    line, self.line = self.line, b""
                    self.handle(line.decode("utf-8", "replace"))
                elif c == b"\x03":
                    self.line = b""
                    self.out(b"^C\r\n" + PROMPT)
                else:
                    self.line += c
                    if self.state not in ("password", "pwchange"):
                        self.out(c)  # tty echo (none for passwords)

    def handle(self, line):
        if self.state == "login":
            if line:
                self.user = line
                self.state = "password"
                self.out(b"Password: ")
            else:
                self.out(LOGIN)
        elif self.state == "password":
            if self.pwchange:
                self.state = "pwchange"
                self.out(b"You are required to change your password immediately (administrator enforced)\r\n"
                         b"New password: ")
            elif line == self.password:
                self.state = "shell"
                self.out(PROMPT)
            else:
                self.state = "login"
                self.out(b"Login incorrect\r\n" + LOGIN)
        elif self.state == "pwchange":
            self.out(b"Retype new password: ")
        elif self.state == "shell":
            m = FRAMED.match(line)
            if m:
                tag, cmd = m.group(1), m.group(2)
                res = self.execute(cmd)
                if res is None:
                    return  # hangs
                out, status = res
                body = out.replace("\n", "\r\n").encode()
                self.out(b"\r\n__V1B_" + tag.encode() + b"__\r\n" + body + (b"\r\n" if body else b"") +
                         b"\r\n__V1E_" + tag.encode() + b"__:" + str(status).encode() + b"\r\n" + PROMPT)
            elif line == "exit":
                self.state = "login"
                self.out(b"logout\r\n\r\n" + LOGIN)
            elif line == "":
                self.out(PROMPT)
            else:
                self.out(b"-sh: " + line.encode() + b": not found\r\n" + PROMPT)

    def execute(self, cmd):
        if cmd == "echo hello":
            return "hello", 0
        if cmd == "false":
            return "", 1
        if cmd == "exit 3":
            return "", 3
        if cmd == "printf 'a\\nb\\n'":
            return "a\nb", 0
        if cmd == "sleep 100":
            return None
        if cmd == "ip -4 -o addr show dev 'eth0'":
            return ("2: eth0    inet 10.42.0.57/24 brd 10.42.0.255 scope global eth0\\       "
                    "valid_lft forever preferred_lft forever"), 0
        if cmd == "ip -4 -o addr show dev 'eth1'":
            return "", 0
        m = re.search(r"grep -qxF '([^']+)' ~/.ssh/authorized_keys", cmd)
        if m:
            key = m.group(1)
            if key not in self.keys:
                self.keys.append(key)
            return str(self.keys.count(key)), 0
        return "sh: unknown", 127


class UartTest(unittest.TestCase):
    def setUp(self):
        self.master, self.slave = os.openpty()
        tty.setraw(self.slave)  # like a real serial line: the host tty does not echo
        self.port = os.ttyname(self.slave)
        self.tmp = tempfile.mkdtemp()
        self.log = os.path.join(self.tmp, "uart.log")
        self.board = None

    def tearDown(self):
        if self.board:
            self.board.stop = True
            self.board.join(1)
        os.close(self.master)
        os.close(self.slave)

    def start(self, **kw):
        self.board = FakeBoard(self.master, **kw)
        self.board.start()

    def cli(self, *args, **kw):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = board_uart.main(["--port", self.port, "--log", self.log, "--probe-timeout", "1.5"] + list(args))
        return rc, out.getvalue(), err.getvalue()

    def test_listen_is_passive_and_logged(self):
        self.start(banner=b"[    1.234567] Booting Linux\r\n" + LOGIN)
        rc, out, _ = self.cli("listen", "--seconds", "1.0")
        self.assertEqual(rc, 0)
        self.assertIn("Booting Linux", out)
        self.assertEqual(self.board.received, b"")  # nothing was sent
        with open(self.log, "rb") as f:
            self.assertIn(b"Booting Linux", f.read())

    def test_state_login(self):
        self.start()
        rc, out, _ = self.cli("state", "--newline")
        self.assertEqual(rc, 0)
        self.assertEqual(out.splitlines()[0], "login")
        self.assertEqual(self.board.received, b"\r")  # exactly one carriage return

    def test_state_is_listen_only_by_default(self):
        self.start()
        rc, out, _ = self.cli("state")
        self.assertEqual(out.splitlines()[0], "silent")
        self.assertEqual(self.board.received, b"")

    def test_never_interrupts_uboot_autoboot(self):
        self.start(state="uboot", banner=b"U-Boot 2022.01\r\nHit any key to stop autoboot:  3 ")
        for args in (["run", "--", "echo hello"], ["ip"], ["state", "--newline"]):
            rc, out, err = self.cli(*args)
            if args[0] == "state":
                self.assertEqual(out.splitlines()[0], "u-boot-autoboot")
            else:
                self.assertEqual(rc, board_uart.EXIT_NOT_SHELL)
                self.assertIn("autoboot", err)
        self.assertEqual(self.board.received, b"")  # not a single byte sent

    def test_password_is_not_logged(self):
        self.start()
        os.environ["UART_TEST_PW"] = "s3cret"
        rc, _, err = self.cli("login", "--user", "petalinux", "--password-env", "UART_TEST_PW")
        self.assertEqual(rc, 0, err)
        with open(self.log, "rb") as f:
            log = f.read()
        self.assertNotIn(b"s3cret", log)
        self.assertIn(b"<redacted 7 bytes>", log)
        self.assertIn(b"petalinux", log)

    def test_run_refuses_at_login_prompt(self):
        self.start()
        rc, _, err = self.cli("run", "--", "echo", "hello")
        self.assertEqual(rc, board_uart.EXIT_NOT_SHELL)
        self.assertIn("login prompt", err)

    def test_login_then_run(self):
        self.start()
        os.environ["UART_TEST_PW"] = "s3cret"
        rc, _, err = self.cli("login", "--user", "petalinux", "--password-env", "UART_TEST_PW")
        self.assertEqual(rc, 0, err)
        rc, out, err = self.cli("run", "--", "echo hello")
        self.assertEqual((rc, out.strip()), (0, "hello"), err)
        rc, out, _ = self.cli("run", "--", "printf 'a\\nb\\n'")
        self.assertEqual(out.strip().splitlines(), ["a", "b"])
        rc, _, _ = self.cli("run", "--", "false")
        self.assertEqual(rc, 1)
        rc, _, _ = self.cli("run", "--", "exit 3")
        self.assertEqual(rc, 3)

    def test_bad_password(self):
        self.start()
        os.environ["UART_TEST_PW"] = "wrong"
        rc, _, err = self.cli("login", "--user", "petalinux", "--password-env", "UART_TEST_PW")
        self.assertEqual(rc, board_uart.EXIT_LOGIN)

    def test_first_login_password_change_is_refused(self):
        self.start(pwchange=True)
        os.environ["UART_TEST_PW"] = "s3cret"
        rc, _, err = self.cli("login", "--user", "petalinux", "--password-env", "UART_TEST_PW")
        self.assertEqual(rc, board_uart.EXIT_LOGIN)
        self.assertIn("board_console", err)
        self.assertNotIn(b"Retype", self.board.received)  # never typed a new password

    def test_run_timeout_sends_ctrl_c(self):
        self.start(state="shell")
        t0 = time.time()
        rc, _, err = self.cli("run", "--timeout", "1", "--", "sleep 100")
        self.assertEqual(rc, board_uart.EXIT_TIMEOUT)
        self.assertLess(time.time() - t0, 6)
        time.sleep(0.2)
        self.assertTrue(self.board.received.endswith(b"\x03"))

    def test_ip(self):
        self.start(state="shell")
        rc, out, _ = self.cli("ip")
        self.assertEqual((rc, out.strip()), (0, "10.42.0.57"))
        rc, out, err = self.cli("ip", "--iface", "eth1")
        self.assertEqual(rc, 1)
        self.assertIn("no IPv4", err)

    def test_install_key_idempotent(self):
        self.start(state="shell")
        key = os.path.join(self.tmp, "k.pub")
        with open(key, "w") as f:
            f.write("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGq6 lab@host\n")
        rc, out, err = self.cli("install-key", "--pubkey", key)
        self.assertEqual(rc, 0, err)
        rc, out, err = self.cli("install-key", "--pubkey", key)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.board.keys, ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGq6 lab@host"])

    def test_install_key_rejects_garbage(self):
        self.start(state="shell")
        key = os.path.join(self.tmp, "bad.pub")
        with open(key, "w") as f:
            f.write("ssh-ed25519 AAAA'; rm -rf / #\n")
        rc, _, err = self.cli("install-key", "--pubkey", key)
        self.assertEqual(rc, board_uart.EXIT_USAGE)
        self.assertEqual(self.board.received, b"")

    def test_bad_port(self):
        rc, _, err = self.cli("--port", "/dev/does-not-exist", "listen")
        self.assertEqual(rc, board_uart.EXIT_SERIAL)

    def test_classify(self):
        c = board_uart.classify
        self.assertEqual(c(b"Hit any key to stop autoboot:  3"), "u-boot")
        self.assertEqual(c(b"\r\nZynq> "), "u-boot")
        self.assertEqual(c(b"[    2.100000] mmc0: new high speed SDHC card\r\n"), "booting")
        self.assertEqual(c(b"\r\nroot@x:~# "), "shell-root")
        self.assertEqual(c(PROMPT), "shell")
        self.assertEqual(c(b""), "silent")
        self.assertEqual(c(b"\r\nPassword: "), "password")
        self.assertEqual(c(b"\r\nYou are required to change your password immediately\r\nNew password: "),
                         "password-change")


if __name__ == "__main__":
    unittest.main(verbosity=1)
