#!/usr/bin/env python3
# Copyright (c) 2026 GigaDevice Semiconductor Inc.
# SPDX-License-Identifier: Apache-2.0
"""Low-level stdio <-> serial bridge for twister's --device-serial-pty.

Twister creates a PTY, connects this process' stdin/stdout to the PTY master,
and opens the PTY slave with pyserial. This bridge forwards bytes between its
stdio and the real serial device using raw termios only, never asserting DTR or
RTS. Legacy RS232 adapters (e.g. PL2303) reject modem-control ioctls with
-ETIMEDOUT (-110), which surfaces in pyserial as "OSError: [Errno 5]"; by
avoiding those ioctls entirely this bridge reads/writes such adapters reliably.
"""

import argparse
import os
import select
import sys
import termios

_BAUD_MAP = {
    9600: termios.B9600,
    19200: termios.B19200,
    38400: termios.B38400,
    57600: termios.B57600,
    115200: termios.B115200,
    230400: termios.B230400,
    460800: getattr(termios, "B460800", termios.B115200),
    921600: getattr(termios, "B921600", termios.B115200),
}


def _open_serial(port, baud):
    speed = _BAUD_MAP.get(int(baud))
    if speed is None:
        raise ValueError(f"unsupported baud rate: {baud}")
    # O_RDWR: twister may also send bytes to the DUT; O_NOCTTY/O_NONBLOCK avoid
    # becoming the controlling terminal and blocking on open.
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    attrs = termios.tcgetattr(fd)
    iflag, oflag, cflag, lflag, ispeed, ospeed, cc = attrs
    iflag = 0
    oflag = 0
    lflag = 0
    cflag = termios.CS8 | termios.CREAD | termios.CLOCAL
    ispeed = ospeed = speed
    cc = list(cc)
    cc[termios.VMIN] = 0
    cc[termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, [iflag, oflag, cflag, lflag, ispeed, ospeed, cc])
    termios.tcflush(fd, termios.TCIOFLUSH)
    return fd


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--serial", required=True)
    parser.add_argument("--baud", required=True)
    args = parser.parse_args()

    ser_fd = _open_serial(args.serial, args.baud)
    stdin_fd = sys.stdin.fileno()
    stdout_fd = sys.stdout.fileno()
    os.set_blocking(stdin_fd, False)

    try:
        while True:
            rlist, _, _ = select.select([ser_fd, stdin_fd], [], [], 1.0)
            if ser_fd in rlist:
                data = os.read(ser_fd, 4096)
                if data:
                    os.write(stdout_fd, data)
            if stdin_fd in rlist:
                try:
                    data = os.read(stdin_fd, 4096)
                except OSError:
                    data = b""
                if data == b"":
                    # stdin closed by twister -> session finished.
                    break
                os.write(ser_fd, data)
    except KeyboardInterrupt:
        pass
    finally:
        os.close(ser_fd)


if __name__ == "__main__":
    main()
