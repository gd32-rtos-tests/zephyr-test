#!/usr/bin/env python3
# Copyright (c) 2026 GigaDevice Semiconductor Inc.
# SPDX-License-Identifier: Apache-2.0
"""Robot Framework library wrapping the existing run_all.py twister harness.

This library is a thin driver layer: it reuses run_all.py (twister command
construction, execution and JSON parsing, and the ResultValidator baseline)
and check_connection.py (GDLink/pyocd probe and serial checks) so there is no
logic duplication. boards.yaml stays the single source of truth.

The library runs inside the local zephyr_test/.venv (robotframework + pyyaml).
The actual `west twister` subprocess is launched by run_all._exec_twister with
the Zephyr venv environment injected, so `west`/`pyocd` resolve correctly even
though Robot itself runs in the lighter local venv.
"""

import os
import sys
import time
from pathlib import Path

from robot.api import logger, SkipExecution
from robot.api.deco import keyword, library
from robot.libraries.BuiltIn import BuiltIn
import yaml

# Make the parent zephyr_test/ importable so we can reuse run_all/check_connection.
_PARENT = Path(__file__).resolve().parent.parent
if str(_PARENT) not in sys.path:
    sys.path.insert(0, str(_PARENT))

import run_all  # noqa: E402
import check_connection  # noqa: E402


def _default_config():
    return os.environ.get("GD32_CONFIG") or str(_PARENT / "boards" / "boards.yaml")


@library(scope="GLOBAL")
class TwisterLibrary:
    """Keywords to check hardware connectivity and run/verify twister scenarios."""

    ROBOT_LIBRARY_VERSION = "1.0"

    def __init__(self, config=None):
        self._config = config or _default_config()
        self._loaded = None
        self._board = None
        self._zephyr_base = None
        self._sections = {}
        self._expected = {}

    # -- internal helpers ------------------------------------------------

    def _load(self):
        """Load and cache board parameters + a BoardTests dispatcher."""
        if self._loaded is not None:
            return self._loaded
        (board_name, platform, serial, baud, opt_levels,
         west_flash, serial_pty, test_sections,
         expected_map) = run_all._load_from_yaml(
             self._config, run_all.env_board_override(), run_all.env_overrides())
        self._expected = expected_map
        # Robot path does not call run_all.main(), so propagate the board's
        # serial_pty choice to the module-level toggle used by _exec_twister.
        run_all.SERIAL_PTY_ENABLED = serial_pty
        # Same for the board-level extra_kconfig that main() passes as -x.
        with open(self._config, "r", encoding="utf-8") as fp:
            board_raw = ((yaml.safe_load(fp) or {}).get("boards", {}) or {}).get(
                board_name) or {}
        run_all.EXTRA_KCONFIG[:] = [
            str(k).strip() for k in (board_raw.get("extra_kconfig") or [])
            if str(k).strip()]
        zephyr_base = run_all.find_zephyr_base()
        if zephyr_base is None:
            raise RuntimeError("Cannot find Zephyr base (set ZEPHYR_BASE)")
        self._zephyr_base = zephyr_base
        self._board = run_all.BoardTests(platform, serial, baud, zephyr_base, west_flash)
        # Index sections by run_all-style test name for enable lookup.
        self._sections = {
            name: (periph, path, fixture, scenario, enabled)
            for (periph, name, path, fixture, scenario, enabled) in test_sections
        }
        self._loaded = {
            "board_name": board_name,
            "platform": platform,
            "serial": serial,
            "baud": baud,
            "opt_levels": opt_levels,
            "west_flash": west_flash,
        }
        return self._loaded

    # -- keywords --------------------------------------------------------

    @keyword("Connect And Verify Hardware")
    def connect_and_verify_hardware(self):
        """Suite Setup: verify the GDLink/pyocd probe and the serial console.

        Fails the whole suite early if the hardware is not ready, mirroring
        check_connection.py.
        """
        cfg = self._load()
        platform = cfg["platform"]
        serial = cfg["serial"]
        baud = cfg["baud"]

        logger.info(f"Board: {cfg['board_name']} ({platform})")

        probe_ok, probe_msg, _ = check_connection.check_pyocd_probe()
        logger.info(f"pyocd/GDLink: {probe_msg}")
        if not probe_ok:
            raise AssertionError(f"Probe check failed: {probe_msg}")

        ser_ok, ser_msg = check_connection.check_serial(serial, baud)
        logger.info(f"serial: {ser_msg}")
        if not ser_ok:
            raise AssertionError(f"Serial check failed: {ser_msg}")

        logger.info("Hardware connection OK (probe + serial).")

    @keyword("Run Twister And Verify Baseline")
    def run_twister_and_verify_baseline(self, periph, test_name, test_path,
                                        fixture, scenario, opt):
        """Run one twister scenario and validate it against the baseline.

        `test_name` is the run_all-style name, e.g. "spi.spi_loopback".
        For a test present in ResultValidator.BASELINE the pass/skip counts and
        the allowed-skip list are enforced; otherwise only a PASS status is
        required.
        """
        cfg = self._load()
        runner = self._board.get_runner(periph)
        if runner is None:
            raise AssertionError(f"No twister runner for peripheral '{periph}'")

        logger.info(f"Running {test_name} @ -{opt} (scenario={scenario})")
        result = runner(test_path, fixture, opt, scenario)
        self._log_detail(test_name, opt, result)

        ok, errors = self._verify(test_name, opt, result)
        if not ok:
            raise AssertionError("Baseline check failed:\n  - " + "\n  - ".join(errors))

    @keyword("Run Peripheral Test")
    def run_peripheral_test(self, test_name):
        """Run one named test item across all configured opt levels.

        The enable decision comes from boards.yaml (single source of truth):
          * test not present in the config  -> the case is skipped;
          * test present but disabled        -> the case is skipped;
          * otherwise it is built/flashed/run for every opt level and each
            result is validated against the baseline.

        `test_name` is the run_all-style name, e.g. "spi.spi_loopback".
        """
        cfg = self._load()
        section = self._sections.get(test_name)

        # Non-participating items are pruned before execution by
        # PruneDisabled.py, so a disabled/absent entry should not reach here.
        # The guards below remain as a safety net for direct invocations
        # (e.g. running a single --test without the prerunmodifier).
        if section is None:
            raise SkipExecution(
                f"NOT TESTED: {test_name} absent from "
                f"{Path(self._config).name}")
        periph, test_path, fixture, scenario, enabled = section
        if not enabled:
            raise SkipExecution(
                f"NOT TESTED: {test_name} disabled in "
                f"{Path(self._config).name}")

        runner = self._board.get_runner(periph)
        if runner is None:
            raise AssertionError(f"No twister runner for peripheral '{periph}'")

        all_errors = []
        inter_opt_delay = 0.0
        if periph == "usart" and len(cfg["opt_levels"]) > 1:
            try:
                inter_opt_delay = max(
                    0.0,
                    float(os.environ.get("TWISTER_USART_INTER_OPT_DELAY_SEC", "4")),
                )
            except ValueError:
                inter_opt_delay = 4.0

        for index, opt in enumerate(cfg["opt_levels"]):
            if index > 0 and inter_opt_delay > 0:
                logger.info(
                    f"Cooling down {inter_opt_delay:.1f}s before rerunning "
                    f"{test_name} @ -{opt}")
                time.sleep(inter_opt_delay)
            logger.info(f"Running {test_name} @ -{opt} (scenario={scenario})")
            result = runner(test_path, fixture, opt, scenario)
            self._log_detail(test_name, opt, result)
            ok, errors = self._verify(test_name, opt, result)
            if not ok:
                all_errors.extend(errors)

        if all_errors:
            raise AssertionError(
                "Baseline check failed:\n  - " + "\n  - ".join(all_errors))

    # -- logging ---------------------------------------------------------

    @staticmethod
    def _log_detail(test_name, opt, result):
        """Log the per-suite / per-testcase breakdown into log.html.

        The format mirrors run_all.py so the Robot report carries the same
        detail as the standalone runner: a header line, one SUITE line per
        suite with pass/fail/skip/total + duration, one line per testcase
        with its status and duration, and a per-test SUMMARY footer.
        """
        from datetime import datetime
        lines = []
        ts = datetime.now().strftime("%H:%M:%S")
        lines.append(
            f"[{ts}] {test_name} @ -{opt} - {result.get('status')} "
            f"({result.get('duration')}s)")
        if result.get("cmd"):
            lines.append(f"  CMD: {result['cmd']}")
        suites = result.get("suites", [])
        for si in suites:
            status_str = "PASS" if si["status"] == "passed" else "FAIL"
            lines.append(
                f"  SUITE {status_str} - {si['pct']:.2f}% [{si['name']}]: "
                f"pass = {si['passed']}, fail = {si['failed']}, "
                f"skip = {si['skipped']}, total = {si['total']} "
                f"duration = {float(si['execution_time']):.3f} seconds")
            for tc in si.get("testcases", []):
                tc_status = tc.get("status", "unknown").upper()
                tc_id = tc.get("identifier", "")
                tc_time = float(tc.get("execution_time", 0))
                lines.append(
                    f"   - {tc_status:7s} - [{tc_id}] "
                    f"duration = {tc_time:.3f} seconds")
        if suites:
            total_pass = sum(s["passed"] for s in suites)
            total_fail = sum(s["failed"] for s in suites)
            total_skip = sum(s["skipped"] for s in suites)
            total_all = sum(s["total"] for s in suites)
            lines.append(
                f"  ------ {test_name} SUMMARY: pass = {total_pass}, "
                f"fail = {total_fail}, skip = {total_skip}, "
                f"total = {total_all} ------")
        logger.info("\n".join(lines))

        # Alert on any newly introduced skip: a skipped testcase whose name is
        # not in the baseline allowed-skips list. Surfaced as a Robot WARN so it
        # shows up prominently at the top of log.html (the baseline check in
        # _verify still fails the test on top of this reminder).
        baseline = run_all.ResultValidator.BASELINE.get(test_name)
        if baseline is not None:
            allowed = baseline.get("allowed_skips", set())
            actual = set()
            for si in suites:
                for tc in si.get("testcases", []):
                    if tc.get("status") == "skipped":
                        actual.add(run_all.ResultValidator._skip_suffix(
                            tc.get("identifier", "")))
            new_skips = sorted(actual - allowed)
            if new_skips:
                logger.warn(
                    f"[{test_name} @ -{opt}] NEW SKIP detected "
                    f"(not in baseline allowed_skips): " + ", ".join(new_skips))

        # Alert on any blocked testcase: "blocked" means the case never ran
        # because a prerequisite failed/errored, so it always warrants a WARN
        # regardless of the baseline (it is never an allowed/expected state).
        blocked = set()
        for si in suites:
            for tc in si.get("testcases", []):
                if tc.get("status") == "blocked":
                    blocked.add(run_all.ResultValidator._skip_suffix(
                        tc.get("identifier", "")))
        if blocked:
            logger.warn(
                f"[{test_name} @ -{opt}] BLOCKED testcase(s) detected "
                f"(prerequisite failed, never ran): " + ", ".join(sorted(blocked)))

        if result.get("status") == "FAIL" and result.get("output"):
            tail = "\n".join(result.get("output", "").splitlines()[-25:])
            logger.error("Twister output (tail):\n" + tail)

    # -- verification ----------------------------------------------------

    def _verify(self, test_name, opt, result):
        """Return (ok, errors) for a single test result."""
        baseline = run_all.ResultValidator.BASELINE
        if test_name in baseline or test_name in self._expected:
            validator = run_all.ResultValidator(
                {(test_name, opt): result}, [opt], self._expected)
            ok = validator.validate()
            return ok, validator.errors
        # Not in the baseline: only require a PASS status.
        if result.get("status") != "PASS":
            detail = (result.get("details") or "").splitlines()
            first = detail[0] if detail else "see twister-out"
            return False, [f"{test_name} @ -{opt}: status={result.get('status')} "
                           f"(expected PASS) - {first}"]
        return True, []
