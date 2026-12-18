#!/usr/bin/env python3
# Copyright (c) 2026 GigaDevice Semiconductor Inc.
# SPDX-License-Identifier: Apache-2.0
"""Pre-flight connection checker for the run_all.py test harness.

Reads boards.yaml and verifies, for every enabled board, that:
  1. the GDLink debug probe is reachable through pyocd (the --runner=pyocd
     used by west_flash), and
  2. the configured serial console can be opened at the configured baud rate.

Run this before run_all.py to confirm the hardware is wired up correctly.
Exit code 0 means every enabled board passed; non-zero means at least one
check failed.
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

# Serial open/baud check uses the Linux stdlib termios so it has no external
# dependency (works even when pyserial is not installed / venv not active).
try:
    import termios
except ImportError:
    termios = None


def _to_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def load_enabled_boards(config_path):
    """Return a list of (name, cfg) for every enabled board in the YAML."""
    with open(config_path, "r", encoding="utf-8") as fp:
        raw = yaml.safe_load(fp) or {}
    boards = raw.get("boards", {})
    if not isinstance(boards, dict) or not boards:
        raise ValueError("No boards found in YAML config")
    enabled = []
    for name, cfg in boards.items():
        cfg = cfg or {}
        if _to_bool(cfg.get("enabled"), False):
            enabled.append((name, cfg))
    return enabled


def load_boards(config_path, board=None):
    """Return [(name, cfg)]: one named board, or all enabled boards."""
    with open(config_path, "r", encoding="utf-8") as fp:
        raw = yaml.safe_load(fp) or {}
    boards = raw.get("boards", {})
    if not isinstance(boards, dict) or not boards:
        raise ValueError("No boards found in YAML config")
    if board:
        if board not in boards:
            raise ValueError(
                f"board '{board}' not found (available: {', '.join(boards)})")
        return [(board, boards[board] or {})]
    return [(name, cfg or {}) for name, cfg in boards.items()
            if _to_bool((cfg or {}).get("enabled"), False)]


def check_pyocd_probe():
    """Check that pyocd is installed and at least one probe is connected.

    Returns (ok, message, probe_ids) where probe_ids is the list of unique
    IDs reported by `pyocd list`.
    """
    if shutil.which("pyocd") is None:
        return False, "pyocd not found in PATH (activate the Zephyr venv)", []
    try:
        proc = subprocess.run(
            ["pyocd", "list"],
            capture_output=True, text=True, timeout=30,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return False, f"failed to run 'pyocd list': {exc}", []

    out = proc.stdout
    # Lines look like:
    #  0   GigaDevice GDLinker_V2   2B87D88188B35F6277F4005B   n/a
    probe_ids = []
    probe_names = []
    for line in out.splitlines():
        parts = line.split()
        if parts and parts[0].isdigit():
            probe_ids.append(parts[-2] if parts[-1] in ("n/a",) else parts[-1])
            probe_names.append(" ".join(parts[1:-2]) if len(parts) >= 4 else line.strip())

    if not probe_ids:
        return False, "no debug probe detected by pyocd (is GDLink plugged in?)", []
    names = ", ".join(n for n in probe_names if n) or "unknown probe"
    return True, f"{len(probe_ids)} probe(s) detected: {names}", probe_ids


# Map common baud rates to their termios B* speed constants.
def _baud_constant(baud_int):
    if termios is None:
        return None
    return getattr(termios, f"B{baud_int}", None)


def check_serial(port, baud):
    """Check that the serial console exists and can be opened at `baud`.

    Uses the stdlib termios so the check works without pyserial. The port is
    opened non-blocking and exclusively, the requested baud rate is applied,
    then it is closed again.
    """
    if not port:
        return False, "no device_serial configured"
    if not Path(port).exists():
        return False, f"serial device {port} does not exist"
    try:
        baud_int = int(baud)
    except (TypeError, ValueError):
        return False, f"invalid baud rate: {baud!r}"
    if termios is None:
        return False, "termios unavailable (not a POSIX system?)"

    speed = _baud_constant(baud_int)
    if speed is None:
        return False, f"unsupported baud rate for termios: {baud_int}"

    fd = None
    try:
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        attrs = termios.tcgetattr(fd)
        attrs[4] = speed  # ispeed
        attrs[5] = speed  # ospeed
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
    except OSError as exc:
        return False, f"cannot open {port} @ {baud_int}: {exc}"
    finally:
        if fd is not None:
            os.close(fd)
    return True, f"serial {port} @ {baud_int} opened OK"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "-c", "--config", default=str(Path(__file__).resolve().parent / "boards" / "boards.yaml"),
        help="path to boards.yaml (default: alongside this script)",
    )
    parser.add_argument("--board", default=None,
                        help="only check this board (overrides enabled flag)")
    parser.add_argument("--serial", default=None,
                        help="override device_serial for the checked board(s)")
    parser.add_argument("--baud", default=None,
                        help="override device_serial_baud for the checked board(s)")
    args = parser.parse_args()

    print("=" * 70)
    print(" Connection check (GDLink/pyocd + serial console)")
    print("=" * 70)

    try:
        boards = load_boards(args.config, args.board)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"ERROR: {exc}")
        return 2

    if not boards:
        print("No board to check (none enabled; use --board NAME).")
        return 2

    # The probe check is global (probe list is not per-board), do it once.
    probe_ok, probe_msg, _ = check_pyocd_probe()

    all_ok = True
    for name, cfg in boards:
        platform = cfg.get("platform", name)
        port = cfg.get("device_serial", "")
        baud = cfg.get("device_serial_baud", "")
        runner = cfg.get("west_flash", "")
        if args.serial:
            port = args.serial
        if args.baud:
            baud = args.baud

        print(f"\n[board] {name}  ({platform})")
        print(f"  west_flash: {runner or '(default runner)'}")

        # pyocd / GDLink
        mark = "PASS" if probe_ok else "FAIL"
        print(f"  [{mark}] pyocd/GDLink: {probe_msg}")
        all_ok = all_ok and probe_ok

        # serial
        ser_ok, ser_msg = check_serial(port, baud)
        mark = "PASS" if ser_ok else "FAIL"
        print(f"  [{mark}] serial      : {ser_msg}")
        all_ok = all_ok and ser_ok

    print("\n" + "=" * 70)
    if all_ok:
        print("RESULT: ALL PASS - probe and serial connections are ready.")
    else:
        print("RESULT: FAIL - fix the connection issues above before running tests.")
    print("=" * 70)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
