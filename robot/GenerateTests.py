#!/usr/bin/env python3
# Copyright (c) 2026 GigaDevice Semiconductor Inc.
# SPDX-License-Identifier: Apache-2.0
"""Robot Framework pre-run modifier that expands test templates from boards.yaml.

Keeping boards.yaml as the single source of truth, this visitor expands every
enabled template case in gd32_tests.robot into one Robot test case per
optimization level. The generated order is opt-major: all enabled test items run
for one optimization level before the suite moves to the next level. Disabled
items in the YAML are not generated at all.

Usage:
    robot --prerunmodifier GenerateTests.py[:config.yaml] gd32_tests.robot
"""

import os
import sys
from pathlib import Path

from robot.api import SuiteVisitor

_PARENT = Path(__file__).resolve().parent.parent
if str(_PARENT) not in sys.path:
    sys.path.insert(0, str(_PARENT))

import run_all  # noqa: E402

_KEYWORD = "Run Twister And Verify Baseline"


class GenerateTests(SuiteVisitor):
    """Populate the suite with one test per enabled (template case x opt level)."""

    def __init__(self, config=None):
        self._config = (config or os.environ.get("GD32_CONFIG")
                        or str(_PARENT / "boards" / "boards.yaml"))

    def start_suite(self, suite):
        # Populate the suite once; expand the template tests from the .robot
        # file into opt-major generated cases.
        if getattr(self, "_done", False):
            return

        templates = list(suite.tests)
        (_board_name, _platform, _serial, _baud, opt_levels,
         _west_flash, _serial_pty, test_sections, _expected) = run_all._load_from_yaml(
             self._config, run_all.env_board_override(), run_all.env_overrides())
        # Make the board immediately visible in the Robot report title and suite
        # name, so no one has to dig through logs to know which board was tested.
        suite.name = f"Gd32 Tests - {_board_name}"

        enabled_sections = {
            test_name: (periph_type, test_path, fixture, scenario)
            for (periph_type, test_name, test_path, fixture, scenario, enabled)
            in test_sections if enabled
        }

        suite.tests.clear()
        for opt in opt_levels:
            for template in templates:
                test_name = self._case_name(template)
                if test_name is None:
                    continue

                section = enabled_sections.get(test_name)
                if section is None:
                    continue

                periph_type, test_path, fixture, scenario = section
                test = suite.tests.create(name=f"{template.name} @ -{opt}")
                if template.doc:
                    test.doc = template.doc
                test.tags.add(list(template.tags))
                test.tags.add([f"opt:{opt}"])
                test.body.create_keyword(
                    name=_KEYWORD,
                    args=[periph_type, test_name, test_path, fixture, scenario, opt],
                )

        self._done = True

    def visit_test(self, test):
        # Do not descend into generated tests.
        pass

    @staticmethod
    def _case_name(test):
        for tag in test.tags:
            if "." in tag:
                return tag
        return None
