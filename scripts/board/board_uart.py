#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025-2026 Rocco Martino
"""Non-interactive access to the board UART console (115200 8N1).

Useful before the network works: discover the board IP, run a command and get
its output and exit status, install an ssh key, or just listen.

Commands
  ports                 list candidate serial ports (Digilent FTDI, interface 1)
  listen  [--seconds N] capture output passively (sends nothing)
  state   [--newline]   classify the console (login / password / shell / u-boot /
                        booting / silent). Listens only by default; --newline
                        sends one carriage return first (that STOPS a U-Boot
                        autoboot countdown, so it is opt-in)
  login   --user U (--password-env VAR | --password-file F)
                        log in at a login prompt (refuses the forced password
                        change of the first login: do that with board_console)
  run     [--timeout S] -- CMD...
                        run CMD at a logged-in shell prompt, print its output,
                        exit with its exit status (124 on timeout)
  ip      [--iface eth0] print the IPv4 address of the board interface
  install-key [--pubkey FILE]
                        append an ssh public key to ~/.ssh/authorized_keys of the
                        logged-in user (dropbear reads that file)
  console [--minicom]   interactive terminal with logging (exit: Ctrl-])

Commands that must reach a shell prompt (run, ip, install-key, login,
logout) first listen passively and refuse to send anything while U-Boot is
counting down to autoboot.

Logging: every byte received is appended to the log file (--log, default
scripts/board/logs/uart-YYYYMMDD.log), which therefore contains the board's
echo of whatever is typed (passwords are not echoed by the board). Bytes sent
by the non-interactive commands are logged too, except passwords, which are
logged as "<redacted N bytes>"; the interactive console does not log its
keystrokes separately (their echo is in the received stream).

Exit codes: 0 ok (run: remote status), 2 usage, 3 console not at a shell
prompt, 4 serial port error, 5 login refused / password change required,
124 timeout.
"""

from __future__ import print_function

import argparse
import datetime
import glob
import os
import re
import select
import sys
import time

try:
    import serial  # pyserial
except ImportError:  # pragma: no cover - reported at runtime
    serial = None

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_NOT_SHELL = 3
EXIT_SERIAL = 4
EXIT_LOGIN = 5
EXIT_TIMEOUT = 124

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_LOG_DIR = os.path.join(HERE, "logs")
BYID_GLOB = "/dev/serial/by-id/usb-Digilent*-if01-port0"

# Console states, from the tail of what the board printed.
RE_SHELL = re.compile(rb"(?:^|\n)[^\n]*[$#] ?$")
RE_LOGIN = re.compile(rb"login: ?$")
RE_PASSWORD = re.compile(rb"[Pp]assword: ?$")
RE_PWCHANGE = re.compile(rb"(You are required to change your password|New password: ?$|Retype new password|"
                         rb"Current password: ?$|password has expired)")
RE_LOGIN_BAD = re.compile(rb"Login incorrect")
RE_UBOOT = re.compile(rb"(Zynq> ?$|Hit any key to stop autoboot)")
RE_AUTOBOOT = re.compile(rb"Hit any key to stop autoboot")
RE_KERNEL = re.compile(rb"\[\s*\d+\.\d+\]")
RE_ANSI = re.compile(rb"\x1b\[[0-9;?]*[ -/]*[@-~]")


class UartError(Exception):
    pass


def find_ports(serial_filter=""):
    """Digilent FTDI interface-1 ports (the UART on Zybo/Basys boards)."""
    ports = sorted(glob.glob(BYID_GLOB))
    if serial_filter:
        ports = [p for p in ports if serial_filter in os.path.basename(p)]
    return ports


def resolve_port(port, serial_filter=""):
    if port and port != "auto":
        return port
    ports = find_ports(serial_filter)
    if len(ports) == 1:
        return ports[0]
    if not ports:
        raise UartError("no Digilent UART found (looked for %s%s); is the board's PROG/UART micro-USB "
                        "connected?" % (BYID_GLOB, " with serial " + serial_filter if serial_filter else ""))
    raise UartError("several Digilent UARTs found, set BOARD_UART or BOARD_UART_SERIAL (see "
                    "board_jtag_program --list for which serial is the Zybo):\n  " + "\n  ".join(ports))


def clean_text(data):
    """bytes from the console -> printable text (no CR, no ANSI sequences)."""
    data = RE_ANSI.sub(b"", data).replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return data.decode("utf-8", "replace")


def last_line(buf):
    tail = buf.replace(b"\r", b"")
    i = tail.rfind(b"\n")
    return tail[i + 1:] if i >= 0 else tail


def classify(buf):
    """State of the console from the bytes received so far."""
    tail = buf[-600:].replace(b"\r", b"")
    line = last_line(tail)
    if RE_PWCHANGE.search(tail[-300:]) and (line.endswith(b": ") or line.endswith(b":")):
        return "password-change"
    if RE_PASSWORD.search(line):
        return "password"
    if RE_LOGIN.search(line):
        return "login"
    if RE_UBOOT.search(tail[-200:]):
        return "u-boot"
    if RE_SHELL.search(line):
        return "shell-root" if line.rstrip().endswith(b"#") else "shell"
    if RE_KERNEL.search(tail):
        return "booting"
    if not buf:
        return "silent"
    return "unknown"


class Console(object):
    """Serial console with byte-level logging and regex waits."""

    def __init__(self, port, baud, log_path, label):
        if serial is None:
            raise UartError("pyserial is not installed (pip3 install --user pyserial)")
        self.port = port
        self.t0 = time.time()
        d = os.path.dirname(log_path)
        if d and not os.path.isdir(d):
            os.makedirs(d)
        self.log = open(log_path, "ab")
        self.log.write(("\n==== %s board_uart %s port=%s baud=%d ====\n"
                        % (datetime.datetime.now().isoformat(timespec="seconds"), label, port, baud)).encode())
        self.log.flush()
        s = serial.Serial()
        s.port = port
        s.baudrate = baud
        s.bytesize = serial.EIGHTBITS
        s.parity = serial.PARITY_NONE
        s.stopbits = serial.STOPBITS_ONE
        s.xonxoff = False
        s.rtscts = False
        s.dsrdtr = False
        s.timeout = 0.05
        try:
            s.dtr = False  # do not wiggle modem lines on open
            s.rts = False
        except (ValueError, IOError, OSError):
            pass
        try:
            s.open()
        except (serial.SerialException, OSError) as e:
            self.log.close()
            raise UartError("cannot open %s: %s (another program using it? group dialout?)" % (port, e))
        self.s = s
        self.buf = b""

    def close(self):
        try:
            self.s.close()
        finally:
            self.log.write(b"\n==== closed ====\n")
            self.log.close()

    def _rx(self, data):
        if data:
            self.buf += data
            self.log.write(data)
            self.log.flush()

    def read_some(self):
        try:
            data = self.s.read(4096)
        except (serial.SerialException, OSError) as e:
            raise UartError("read error on %s: %s" % (self.port, e))
        self._rx(data)
        return data

    def send(self, data, secret=False, log=True):
        if log:
            shown = "<redacted %d bytes>" % len(data) if secret else repr(data)
            self.log.write(("\n[TX +%.3fs] %s\n" % (time.time() - self.t0, shown)).encode())
            self.log.flush()
        try:
            self.s.write(data)
            self.s.flush()
        except (serial.SerialException, OSError) as e:
            raise UartError("write error on %s: %s" % (self.port, e))

    def listen(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.read_some()
        return self.buf

    def settle(self, quiet_s=0.3, max_s=3.0):
        """Read until the line has been quiet for quiet_s (bounded by max_s)."""
        end = time.time() + max_s
        last = time.time()
        while time.time() < end:
            if self.read_some():
                last = time.time()
            elif time.time() - last >= quiet_s:
                break
        return self.buf

    def expect(self, regexes, timeout, since=0):
        """Wait until one regex matches self.buf[since:]. Returns (index, match) or (-1, None)."""
        end = time.time() + timeout
        while True:
            view = self.buf[since:]
            for i, rx in enumerate(regexes):
                m = rx.search(view)
                if m:
                    return i, m
            if time.time() >= end:
                return -1, None
            self.read_some()

    def probe(self, send_newline=False, wait_s=2.0, passive_s=1.0):
        """Classify the console. With send_newline, first listen passively
        for passive_s and do not send while U-Boot is counting down."""
        mark = len(self.buf)
        if send_newline:
            self.listen(passive_s)
            if RE_AUTOBOOT.search(self.buf[mark:]):
                return "u-boot-autoboot", self.buf[mark:]
            mark = len(self.buf)
            self.send(b"\r")
        end = time.time() + wait_s
        while time.time() < end:
            self.read_some()
            if classify(self.buf[mark:]) in ("shell", "shell-root", "login", "password", "password-change", "u-boot"):
                self.settle(0.2, 0.5)
                break
        return classify(self.buf[mark:]), self.buf[mark:]


def shell_quote(s):
    return "'" + s.replace("'", "'\"'\"'") + "'"


def ensure_shell(con, args):
    state, _ = con.probe(send_newline=True, wait_s=args.probe_timeout)
    if state in ("shell", "shell-root"):
        return state
    if state == "login" and getattr(args, "user", None) and password_from_args(args) is not None:
        rc = do_login(con, args.user, password_from_args(args), args.probe_timeout + 5)
        if rc == EXIT_OK:
            return "shell"
        raise SystemExit(rc)
    msg = {
        "login": "the console is at a login prompt: log in first (board_uart.py login, or board_console)",
        "password": "the console is waiting for a password: finish the login with board_console",
        "password-change": "the board requires a password change: do it interactively with board_console",
        "u-boot": "the board is in U-Boot, not Linux (boot mode jumper? SD card?)",
        "u-boot-autoboot": "U-Boot is counting down to autoboot: nothing was sent (a key would stop it); retry in a few seconds",
        "booting": "the board is still booting; retry in a few seconds",
        "silent": "no answer on the UART (board off, wrong port, or console on another device)",
    }.get(state, "the console is not at a shell prompt (state: %s)" % state)
    print("board_uart: " + msg, file=sys.stderr)
    raise SystemExit(EXIT_NOT_SHELL)


def run_command(con, command, timeout, interrupt=True):
    """Runs command in a subshell; returns (status, output_text). status None on timeout."""
    tag = "%08x" % (int(time.time() * 1e6) & 0xFFFFFFFF)
    begin = "__V1B_" + tag + "__"
    end = "__V1E_" + tag + "__"
    # The markers are printed from two halves so the echoed command line
    # never contains them verbatim.
    line = ("printf '\\n%%s%%s\\n' \"__V1B_\" \"%s__\"; ( %s ); printf '\\n%%s%%s:%%s\\n' \"__V1E_\" \"%s__\" \"$?\"\r"
            % (tag, command, tag))
    mark = len(con.buf)
    con.send(line.encode())
    rx_begin = re.compile(b"\n" + re.escape(begin.encode()) + b"\r?\n")
    rx_end = re.compile(b"\n" + re.escape(end.encode()) + rb":(\d+)\r?\n")
    i, mb = con.expect([rx_begin], timeout, since=mark)
    if i < 0:
        if interrupt:
            con.send(b"\x03")
        return None, clean_text(con.buf[mark:])
    start = mark + mb.end()
    i, me = con.expect([rx_end], timeout, since=start)
    if i < 0:
        if interrupt:
            con.send(b"\x03")
        return None, clean_text(con.buf[start:])
    body = con.buf[start:start + me.start()]
    con.expect([RE_SHELL], 2.0, since=start + me.end())
    return int(me.group(1)), clean_text(body)


def password_from_args(args):
    if getattr(args, "password_env", None):
        v = os.environ.get(args.password_env)
        if v is None:
            raise UartError("environment variable %s is not set" % args.password_env)
        return v
    if getattr(args, "password_file", None):
        with open(args.password_file) as f:
            return f.readline().rstrip("\n")
    return None


def do_login(con, user, password, timeout):
    mark = len(con.buf)
    con.send(user.encode() + b"\r")
    i, _ = con.expect([RE_PASSWORD, RE_PWCHANGE, RE_SHELL], timeout, since=mark)
    if i == 1:
        print("board_uart: password change required at first login: do it interactively with board_console",
              file=sys.stderr)
        return EXIT_LOGIN
    if i == 2 and classify(con.buf[mark:]).startswith("shell"):
        return EXIT_OK
    if i < 0:
        print("board_uart: no password prompt after the user name", file=sys.stderr)
        return EXIT_TIMEOUT
    mark = len(con.buf)
    con.send(password.encode() + b"\r", secret=True)
    i, _ = con.expect([RE_PWCHANGE, RE_LOGIN_BAD, RE_LOGIN, RE_SHELL], timeout, since=mark)
    if i == 0:
        print("board_uart: password change required: do it interactively with board_console", file=sys.stderr)
        return EXIT_LOGIN
    if i in (1, 2):
        print("board_uart: login refused", file=sys.stderr)
        return EXIT_LOGIN
    if i < 0:
        print("board_uart: no shell prompt after login", file=sys.stderr)
        return EXIT_TIMEOUT
    return EXIT_OK


RE_PUBKEY = re.compile(r"^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)) [A-Za-z0-9+/=]+( [\x21-\x7e ]*)?$")


def default_pubkey():
    env = os.environ.get("BOARD_SSH_KEY")
    cands = ([env + ".pub"] if env else []) + [os.path.expanduser("~/.ssh/zybo_lab_ed25519.pub"),
                                              os.path.expanduser("~/.ssh/id_ed25519.pub")]
    for c in cands:
        if os.path.isfile(c):
            return c
    return None


def interactive(con):  # pragma: no cover - needs a real terminal
    import termios
    import tty
    print("board_uart: console on %s, log %s. Exit with Ctrl-]" % (con.port, con.log.name), file=sys.stderr)
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        while True:
            r, _, _ = select.select([fd, con.s.fileno()], [], [], 0.1)
            if fd in r:
                data = os.read(fd, 1024)
                if b"\x1d" in data:
                    break
                con.send(data, log=False)  # the board's echo is logged as RX
            if con.s.fileno() in r:
                data = con.read_some()
                if data:
                    os.write(sys.stdout.fileno(), data)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    print("\r\nboard_uart: console closed", file=sys.stderr)


def build_parser():
    p = argparse.ArgumentParser(prog="board_uart.py", description=__doc__.split("\n\n")[0],
                                epilog="Configuration defaults come from BOARD_UART, BOARD_UART_SERIAL, "
                                       "BOARD_UART_BAUD (see scripts/board/board.env).",
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", default=os.environ.get("BOARD_UART", "auto"),
                   help="serial device, or 'auto' for the Digilent FTDI interface 1 (default: %(default)s)")
    p.add_argument("--serial", default=os.environ.get("BOARD_UART_SERIAL", ""),
                   help="FTDI serial number filter for auto-detection")
    p.add_argument("--baud", type=int, default=int(os.environ.get("BOARD_UART_BAUD", "115200")))
    p.add_argument("--log", default=None, help="log file (default: %s/uart-YYYYMMDD.log)" % DEFAULT_LOG_DIR)
    p.add_argument("--probe-timeout", type=float, default=3.0, help="seconds to wait for a prompt")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("ports", help="list candidate ports")
    sp = sub.add_parser("listen", help="passive capture")
    sp.add_argument("--seconds", type=float, default=5.0)
    sp.add_argument("--quiet", action="store_true", help="only write the log")
    sp = sub.add_parser("state", help="classify the console")
    sp.add_argument("--newline", action="store_true",
                    help="send one carriage return first (stops a U-Boot autoboot countdown!)")
    sp = sub.add_parser("login", help="log in at the login prompt")
    sp.add_argument("--user", required=True)
    g = sp.add_mutually_exclusive_group(required=True)
    g.add_argument("--password-env", metavar="VAR")
    g.add_argument("--password-file", metavar="FILE")
    sub.add_parser("logout", help="exit the shell")
    sp = sub.add_parser("run", help="run a command at the shell prompt")
    sp.add_argument("--timeout", type=float, default=30.0)
    sp.add_argument("--no-interrupt", action="store_true", help="do not send Ctrl-C on timeout")
    sp.add_argument("--user", help="log in with this user if at a login prompt")
    g = sp.add_mutually_exclusive_group()
    g.add_argument("--password-env", metavar="VAR")
    g.add_argument("--password-file", metavar="FILE")
    sp.add_argument("command", nargs=argparse.REMAINDER)
    sp = sub.add_parser("ip", help="print the board IPv4 address")
    sp.add_argument("--iface", default="eth0")
    sp = sub.add_parser("install-key", help="append an ssh public key to authorized_keys")
    sp.add_argument("--pubkey", default=None)
    sp = sub.add_parser("console", help="interactive terminal (Ctrl-] exits)")
    sp.add_argument("--minicom", action="store_true", help="use minicom -C <log> instead")
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.cmd:
        parser.print_help()
        return EXIT_USAGE
    try:
        if args.cmd == "ports":
            ports = find_ports(args.serial)
            for pth in ports:
                print("%s -> %s" % (pth, os.path.realpath(pth)))
            if not ports:
                print("no Digilent UART found (%s)" % BYID_GLOB, file=sys.stderr)
                return EXIT_SERIAL
            return EXIT_OK
        port = resolve_port(args.port, args.serial)
        log = args.log or os.path.join(DEFAULT_LOG_DIR, "uart-%s.log" % datetime.date.today().strftime("%Y%m%d"))
        if args.cmd == "console" and args.minicom:  # pragma: no cover - interactive
            os.execvp("minicom", ["minicom", "-D", port, "-b", str(args.baud), "-C", log])
        con = Console(port, args.baud, log, args.cmd)
    except UartError as e:
        print("board_uart: %s" % e, file=sys.stderr)
        return EXIT_SERIAL
    try:
        return dispatch(con, args)
    except UartError as e:
        print("board_uart: %s" % e, file=sys.stderr)
        return EXIT_SERIAL
    except SystemExit as e:
        return int(e.code) if e.code is not None else 0
    finally:
        con.close()


def dispatch(con, args):
    if args.cmd == "listen":
        data = con.listen(args.seconds)
        if not args.quiet:
            sys.stdout.write(clean_text(data))
        print("board_uart: %d bytes in %.1f s (log: %s)" % (len(data), args.seconds, con.log.name), file=sys.stderr)
        return EXIT_OK
    if args.cmd == "state":
        state, data = con.probe(send_newline=args.newline, wait_s=args.probe_timeout)
        tail = clean_text(data).strip().splitlines()[-3:]
        print(state)
        for t in tail:
            print("  | " + t)
        return EXIT_OK
    if args.cmd == "login":
        state, _ = con.probe(send_newline=True, wait_s=args.probe_timeout)
        if state == "u-boot-autoboot":
            print("board_uart: U-Boot is counting down to autoboot; nothing was sent", file=sys.stderr)
            return EXIT_NOT_SHELL
        if state.startswith("shell"):
            print("board_uart: already logged in", file=sys.stderr)
            return EXIT_OK
        if state != "login":
            print("board_uart: not at a login prompt (state: %s)" % state, file=sys.stderr)
            return EXIT_NOT_SHELL
        return do_login(con, args.user, password_from_args(args), args.probe_timeout + 7)
    if args.cmd == "logout":
        ensure_shell(con, args)
        con.send(b"exit\r")
        con.expect([RE_LOGIN], 5.0, since=len(con.buf) - 1)
        return EXIT_OK
    if args.cmd == "run":
        cmd = args.command[1:] if args.command[:1] == ["--"] else args.command
        if not cmd:
            print("board_uart: run needs a command", file=sys.stderr)
            return EXIT_USAGE
        command = " ".join(cmd) if len(cmd) > 1 else cmd[0]
        ensure_shell(con, args)
        status, out = run_command(con, command, args.timeout, interrupt=not args.no_interrupt)
        sys.stdout.write(out.lstrip("\n"))
        if status is None:
            print("board_uart: timeout after %.0f s%s" % (args.timeout, "" if args.no_interrupt else " (sent Ctrl-C)"),
                  file=sys.stderr)
            return EXIT_TIMEOUT
        return status
    if args.cmd == "ip":
        ensure_shell(con, args)
        status, out = run_command(con, "ip -4 -o addr show dev %s" % shell_quote(args.iface), 10.0)
        m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)/(\d+)", out or "")
        if status != 0 or not m:
            print("board_uart: no IPv4 address on %s (DHCP not done? cable?)\n%s" % (args.iface, out.strip()),
                  file=sys.stderr)
            return 1
        print(m.group(1))
        return EXIT_OK
    if args.cmd == "install-key":
        path = args.pubkey or default_pubkey()
        if not path or not os.path.isfile(path):
            print("board_uart: no public key found; create one with board_ssh_setup --generate", file=sys.stderr)
            return EXIT_USAGE
        with open(path) as f:
            key = f.readline().strip()
        if not RE_PUBKEY.match(key) or "'" in key:
            print("board_uart: %s does not look like an OpenSSH public key" % path, file=sys.stderr)
            return EXIT_USAGE
        ensure_shell(con, args)
        q = shell_quote(key)
        cmd = ("umask 077 && mkdir -p ~/.ssh && touch ~/.ssh/authorized_keys && "
               "(grep -qxF %s ~/.ssh/authorized_keys || echo %s >> ~/.ssh/authorized_keys) && "
               "chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys && grep -cxF %s ~/.ssh/authorized_keys"
               % (q, q, q))
        status, out = run_command(con, cmd, 15.0)
        if status != 0 or out.strip().splitlines()[-1:] != ["1"]:
            print("board_uart: key installation failed (status %s):\n%s" % (status, out), file=sys.stderr)
            return 1
        print("installed %s for the console user (~/.ssh/authorized_keys)" % path)
        return EXIT_OK
    if args.cmd == "console":  # pragma: no cover - interactive
        interactive(con)
        return EXIT_OK
    return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
