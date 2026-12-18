#!/usr/bin/env python3
# Copyright (c) 2026 GigaDevice Semiconductor Inc.
# SPDX-License-Identifier: Apache-2.0
"""Pre-flight check: confirm `west` is reachable for the twister subprocess.

Reuses run_all._find_zephyr_venv_bin() (auto-discovers a venv under
<workspace>/.venvs/*, or honours $ZEPHYR_VENV / an active $VIRTUAL_ENV) and
falls back to `west` already being on PATH. Exit 0 if reachable, 1 otherwise.
"""

import os
import shutil
import sys
from pathlib import Path

_TEST_DIR = Path(os.environ.get("TEST_DIR", Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(_TEST_DIR))

import run_all  # noqa: E402


def main():
    venv_bin = run_all._find_zephyr_venv_bin()
    if venv_bin is not None:
        print(f"west via venv: {venv_bin}")
        return 0
    on_path = shutil.which("west")
    if on_path:
        print(f"west via PATH: {on_path}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
