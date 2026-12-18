#!/usr/bin/env python3
# Copyright (c) 2026 GigaDevice Semiconductor Inc.
# SPDX-License-Identifier: Apache-2.0
"""Robot Framework pre-run modifier that prunes non-participating test cases.

The .robot file statically documents one case per test class. boards.yaml is
the single source of truth for which classes participate. A class that is
disabled (or absent) in boards.yaml did NOT participate in the run, so it must
not appear in the report at all -- otherwise its "skip" would be conflated with
the genuine per-testcase skips that occur inside a participating test.

This visitor removes every test whose run_all-style name (carried as a tag,
e.g. "spi.spi_loopback") is not enabled in boards.yaml. The remaining tests run
normally; their internal allowed-skips stay inside a PASS result.

Usage:
    robot --prerunmodifier PruneDisabled.py[:config.yaml] gd32_tests.robot
"""

import sys
from pathlib import Path

from robot.api import SuiteVisitor

_PARENT = Path(__file__).resolve().parent.parent
if str(_PARENT) not in sys.path:
    sys.path.insert(0, str(_PARENT))

import run_all  # noqa: E402


class PruneDisabled(SuiteVisitor):
    """Drop test cases whose boards.yaml entry is disabled or absent."""

    def __init__(self, config=None):
        self._config = config or str(_PARENT / "boards" / "boards.yaml")
        (_board, _platform, _serial, _baud, _opt_levels,
         _west_flash, _serial_pty, test_sections, _expected) = run_all._load_from_yaml(
             self._config)
        # Names that actually participate (enabled in boards.yaml).
        self._enabled = {
            test_name for (_p, test_name, _tp, _fx, _sc, enabled)
            in test_sections if enabled
        }

    def start_suite(self, suite):
        # Keep only the tests whose run_all-style name tag is enabled.
        kept = [t for t in suite.tests if self._case_name(t) in self._enabled]
        suite.tests = kept

    @staticmethod
    def _case_name(test):
        # The run_all-style name is the dotted tag, e.g. "spi.spi_loopback".
        for tag in test.tags:
            if "." in tag:
                return tag
        return None
