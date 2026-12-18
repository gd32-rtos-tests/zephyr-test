#!/usr/bin/env python3
# Copyright (c) 2026 GigaDevice Semiconductor Inc.
# SPDX-License-Identifier: Apache-2.0
"""Offline helpers backing the run_all.py command-line sub-actions.

These utilities never build or flash hardware; they only parse boards.yaml and
the Zephyr testcase.yaml/sample.yaml files, so they are safe to run anywhere.

Backed sub-actions (see run_all.py --help):
  --check-config    validate boards.yaml structure and field values
  --hw-guide        print the required hardware wiring for a board
  --pin-guide       print which pins must be jumpered/shorted per test, parsed
                    directly from each test's board overlay file (no manual
                    boards.yaml text to keep in sync)
  --scan-tests      snapshot the twister scenarios available under the configured
                    test roots (parsed from testcase.yaml)
  --diff-tests      diff a fresh scan against the stored snapshot (detects tests
                    added / removed by a new Zephyr version)
  --coverage        report configured vs. available scenarios per board (gaps)
  --list-negative   discover negative / expect-fail tests and whether the config
                    wires them in
"""

import json
import re
from pathlib import Path

import yaml

VALID_OPT_LEVELS = {"default", "O0", "O1", "O2", "O3", "Os", "Ofast", "Og"}

# Single-word tokens that hint a scenario / tag describes a negative test. These
# are matched against dotted/underscore tokens (so "default" does NOT match
# "fault").
NEGATIVE_TOKENS = frozenset(("negative", "fault", "invalid", "illegal"))
# Multi-part markers matched as substrings.
NEGATIVE_SUBSTR = ("expect_fail", "expectfail", "error_inject", "err_inject",
                   "fault_inject")


def _looks_negative(text):
    """True if a scenario name or tag looks like a negative/fault test."""
    low = str(text).lower()
    tokens = re.split(r"[.\-_ ]+", low)
    return (any(t in NEGATIVE_TOKENS for t in tokens)
            or any(sub in low for sub in NEGATIVE_SUBSTR))

# ztest macros that mark a test case as expected-to-fail (a positive result for
# a negative test means the injected fault was correctly detected).
EXPECT_FAIL_MACROS = ("ztest_test_expect_fail", "ztest_expect_fail",
                      "ZTEST_EXPECT_FAIL", "Z_TEST_EXPECT_FAILURE")

SNAPSHOT_DIR_REL = "testout/snapshots"

# Built-in wiring guidance keyed by twister fixture name. Config hw_setup fields
# override these; they exist so a tester gets guidance even before the config is
# annotated.
FIXTURE_HW_GUIDE = {
    "spi_loopback": "SPI loopback: short the SPI MOSI and MISO test pins together "
                    "(see the board spi test overlay for the exact pins).",
    "i2c_at24": "I2C AT24: connect an AT24 EEPROM to the test I2C bus (SDA, SCL "
                "plus pull-up resistors), matching the board i2c overlay.",
    "gpio_loopback": "GPIO loopback: jumper the two GPIO test pins together "
                     "(see the board gpio test overlay).",
    "": "No external wiring required (on-chip / self-contained test).",
}

# Fallback guidance keyed by peripheral type when no fixture-specific text exists.
PERIPH_HW_GUIDE = {
    "usart": "USART: short the UART TX and RX test pins together for loopback "
             "(see the board uart test overlay).",
    "gpio": "GPIO: follow the board gpio test overlay; some cases need two pins "
            "jumpered together.",
    "spi": "SPI: short MOSI and MISO together for loopback.",
    "i2c": "I2C: connect the AT24 EEPROM and pull-ups to the test bus.",
    "flash": "Flash: internal flash, no external wiring required.",
    "kernel": "Kernel: no external wiring required.",
}


# --------------------------------------------------------------------------
# Raw config access
# --------------------------------------------------------------------------
def load_raw(config_path):
    """Parse the YAML config and return the raw mapping."""
    with open(config_path, "r", encoding="utf-8") as fp:
        return yaml.safe_load(fp) or {}


def _to_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def iter_boards(raw):
    """Yield (name, cfg) for every board in the config."""
    boards = raw.get("boards", {})
    if isinstance(boards, dict):
        for name, cfg in boards.items():
            yield name, (cfg or {})


def select_board(raw, board=None):
    """Return (name, cfg). With board=None pick the first enabled board."""
    boards = dict(iter_boards(raw))
    if not boards:
        raise ValueError("No boards found in YAML config")
    if board:
        if board not in boards:
            raise ValueError(f"board '{board}' not found in config "
                             f"(available: {', '.join(boards)})")
        return board, boards[board]
    for name, cfg in boards.items():
        if _to_bool(cfg.get("enabled"), False):
            return name, cfg
    raise ValueError("No enabled board found in YAML config "
                     "(use --board NAME to select one explicitly)")


def walk_tests(board_cfg):
    """Yield a normalized dict for every test case defined under a board."""
    peripherals = board_cfg.get("peripherals", {}) or {}
    for periph_type, periph_cfg in peripherals.items():
        periph_cfg = periph_cfg or {}
        periph_enabled = _to_bool(periph_cfg.get("enabled"), True)
        if periph_type == "kernel" and isinstance(periph_cfg.get("groups"), dict):
            for group_name, group_cfg in (periph_cfg.get("groups") or {}).items():
                group_cfg = group_cfg or {}
                g_enabled = periph_enabled and _to_bool(group_cfg.get("enabled"), True)
                yield from _walk_test_map(
                    periph_type, group_cfg, g_enabled,
                    periph_cfg.get("hw_setup") or group_cfg.get("hw_setup"))
        else:
            yield from _walk_test_map(
                periph_type, periph_cfg, periph_enabled,
                periph_cfg.get("hw_setup"))


def _walk_test_map(periph_type, container, container_enabled, hw_setup):
    test_path = container.get("test_path", "")
    fixture = container.get("fixture", "")
    for test_id, test_cfg in (container.get("tests", {}) or {}).items():
        test_cfg = test_cfg or {}
        # A test case may override the container test_path/fixture so boards.yaml
        # faithfully declares where each scenario actually lives.
        yield {
            "periph": periph_type,
            "test_id": test_id,
            "name": f"{periph_type}.{test_id}",
            "test_path": test_cfg.get("test_path") or test_path,
            "fixture": test_cfg.get("fixture", fixture),
            "scenario": test_cfg.get("scenario", ""),
            "enabled": container_enabled and _to_bool(test_cfg.get("enabled"), True),
            "expect_fail": _to_bool(test_cfg.get("expect_fail"), False),
            "hw_setup": hw_setup,
        }


# --------------------------------------------------------------------------
# a. config validation  (--check-config)
# --------------------------------------------------------------------------
def check_config(config_path, zephyr_base=None):
    """Validate the config. Return (issues, warnings) as string lists."""
    issues, warnings = [], []
    try:
        raw = load_raw(config_path)
    except (OSError, yaml.YAMLError) as exc:
        return [f"cannot parse YAML: {exc}"], []

    boards = dict(iter_boards(raw))
    if not boards:
        return ["no 'boards' mapping found"], []

    enabled_count = 0
    for name, cfg in boards.items():
        where = f"board '{name}'"
        if _to_bool(cfg.get("enabled"), False):
            enabled_count += 1
        if not cfg.get("platform"):
            issues.append(f"{where}: missing 'platform'")
        if not cfg.get("device_serial"):
            warnings.append(f"{where}: missing 'device_serial'")
        baud = cfg.get("device_serial_baud")
        if baud is not None:
            try:
                int(baud)
            except (TypeError, ValueError):
                issues.append(f"{where}: device_serial_baud '{baud}' is not an int")
        opts = cfg.get("opt_levels", ["default"])
        if isinstance(opts, str):
            opts = [o.strip() for o in opts.split(",") if o.strip()]
        for o in (opts or []):
            if str(o) not in VALID_OPT_LEVELS:
                issues.append(f"{where}: invalid opt level '{o}' "
                              f"(allowed: {', '.join(sorted(VALID_OPT_LEVELS))})")

        seen_scen = {}
        for t in walk_tests(cfg):
            twhere = f"{where} test '{t['name']}'"
            if not t["scenario"]:
                issues.append(f"{twhere}: missing 'scenario'")
            else:
                seen_scen.setdefault(t["scenario"], []).append(t["name"])
            if not t["test_path"]:
                issues.append(f"{twhere}: missing 'test_path'")
            elif zephyr_base is not None:
                tc = Path(zephyr_base) / t["test_path"]
                if not (tc / "testcase.yaml").exists() and not (tc / "sample.yaml").exists():
                    warnings.append(f"{twhere}: test_path '{t['test_path']}' has no "
                                    "testcase.yaml/sample.yaml under Zephyr base")
        for scen, owners in seen_scen.items():
            if len(owners) > 1:
                warnings.append(f"{where}: scenario '{scen}' configured more than once "
                                f"({', '.join(owners)})")

    if enabled_count == 0:
        warnings.append("no board is enabled (run with --board NAME to select one)")
    elif enabled_count > 1:
        warnings.append(f"{enabled_count} boards enabled; the default run picks the "
                        "first. Use --board NAME to be explicit.")
    return issues, warnings


# --------------------------------------------------------------------------
# g. hardware wiring guide  (--hw-guide)
# --------------------------------------------------------------------------
def hw_guide(config_path, board=None):
    """Return printable lines describing required hardware wiring for a board."""
    raw = load_raw(config_path)
    name, cfg = select_board(raw, board)
    lines = [f"Hardware setup for board '{name}' ({cfg.get('platform', '?')}):",
             f"  serial : {cfg.get('device_serial', '?')} @ "
             f"{cfg.get('device_serial_baud', '?')}",
             f"  flasher: {cfg.get('west_flash') or '(default runner)'}",
             ""]
    board_hw = cfg.get("hardware", {}) or {}
    shown = set()
    for t in walk_tests(cfg):
        if not t["enabled"]:
            continue
        key = t["periph"]
        if key in shown:
            continue
        shown.add(key)
        text = (t.get("hw_setup")
                or board_hw.get(key)
                or FIXTURE_HW_GUIDE.get(t["fixture"])
                or PERIPH_HW_GUIDE.get(key)
                or "see the board test overlay for wiring.")
        fixture = t["fixture"] or "(none)"
        lines.append(f"  [{key}] fixture={fixture}")
        lines.append(f"      {text}")
    if len(shown) == 0:
        lines.append("  (no enabled peripheral for this board)")
    return lines


# --------------------------------------------------------------------------
# g2. pin-level short/jumper guide, auto-extracted from test overlays
# (--pin-guide)
# --------------------------------------------------------------------------
# Overlay authors consistently document loopback wiring in a comment
# containing the word "short" (e.g. "Short PD13 (out) to PD14 (in)." or
# "Hardware requirement: short PB1 (MOSI) to PB2 (MISO)."). Parsing that
# comment directly means this guide can never go stale relative to the real
# .overlay file, unlike free-text notes duplicated into boards.yaml.
# Different overlay authors phrase the wiring comment differently ("Short X
# to Y", "Bridge X to Y", "X is shorted to Y", or sometimes no comment at
# all) so free-text comment matching does not generalize across boards.
# Instead, parse the actual DTS properties that MUST exist for each loopback
# test to build/run at all -- these are structural, not prose, so they are
# reliable regardless of who wrote the overlay or which branch it lives on:
#   gpio 2-pin loopback : out-gpios / in-gpios under the "resources" node
#   spi loopback        : mosi-gpios / miso-gpios under "zephyr,user"
#   uart/usart loopback : pinctrl pinmux macros ending in _TX_Pxx / _RX_Pxx
_GPIO_LABEL_RE = re.compile(r"^gpio([a-z])$", re.IGNORECASE)
_HW_REQUIREMENT_RE = re.compile(r"hardware requirement", re.IGNORECASE)
_SHORT_WORD_RE = re.compile(r"short|bridge", re.IGNORECASE)
_IMPERATIVE_SHORT_RE = re.compile(r"^(?:short|bridge)\b", re.IGNORECASE)
_COMMENT_MARKERS_RE = re.compile(r"^(?:/\*+|\*+/?|//)\s*|\s*\*+/$")


def _board_dts_name(cfg):
    """The board name Zephyr uses for boards/<name>.overlay, taken from the
    'platform' field (board/soc[/variant])."""
    platform = str(cfg.get("platform", ""))
    return platform.split("/")[0] if platform else ""


def _gpio_pin_name(label, pin_num):
    """Convert a gpio node label (e.g. 'gpioe') + pin number to a human pin
    name (e.g. 'PE7'). Returns None if the label isn't the gpio<letter> form
    used by all GD32 boards."""
    m = _GPIO_LABEL_RE.match(label)
    return f"P{m.group(1).upper()}{pin_num}" if m else None


def _find_gpios_pin(text, prop_name):
    """Find `<prop_name>-gpios = <&gpioX N ...>;` and return the pin name."""
    m = re.search(rf"{prop_name}-gpios\s*=\s*<&(\w+)\s+(\d+)", text)
    return _gpio_pin_name(*m.groups()) if m else None


def _find_pinmux_pin(text, role):
    """Find a pinctrl pinmux macro token ending in _<role>_P<letter><num>
    (e.g. UART2_TX_PF8, USART1_RX_PA5) and return the pin name."""
    m = re.search(rf"_{role}_(P[A-Z]\d+)\b", text)
    return m.group(1) if m else None


def _structural_wiring(periph_type, overlay_text):
    """Derive the short/jumper instruction straight from the DTS content.
    These properties/macros are mandatory for the test to build at all, so
    this works even when the overlay has no explanatory comment. Returns a
    string, or None if this periph type/overlay doesn't match a known
    loopback shape."""
    if periph_type == "gpio":
        out_pin = _find_gpios_pin(overlay_text, "out")
        in_pin = _find_gpios_pin(overlay_text, "in")
        if out_pin and in_pin:
            return f"Short {out_pin} (out) to {in_pin} (in)."
    elif periph_type == "spi":
        mosi_pin = _find_gpios_pin(overlay_text, "mosi")
        miso_pin = _find_gpios_pin(overlay_text, "miso")
        if mosi_pin and miso_pin:
            return f"Short {mosi_pin} (MOSI) to {miso_pin} (MISO)."
    elif periph_type in ("usart", "uart"):
        tx_pin = _find_pinmux_pin(overlay_text, "TX")
        rx_pin = _find_pinmux_pin(overlay_text, "RX")
        if tx_pin and rx_pin:
            return f"Short {tx_pin} (TX) to {rx_pin} (RX) for loopback."
    return None


def _clean_comment_line(raw_line):
    return _COMMENT_MARKERS_RE.sub("", raw_line.strip()).strip()


def _extract_comment_wiring(overlay_text):
    """Fallback: pull a human-written wiring hint out of the overlay comment
    block, used only when _structural_wiring() can't derive an answer from
    the DTS itself. Matches a "Hardware requirement: ..." line (optionally
    split across two lines) or a standalone "Short/Bridge ..." sentence."""
    cleaned_lines = [_clean_comment_line(rl) for rl in overlay_text.splitlines()]
    picked = []
    for i, cleaned in enumerate(cleaned_lines):
        if not _HW_REQUIREMENT_RE.search(cleaned):
            continue
        if _SHORT_WORD_RE.search(cleaned):
            picked.append(cleaned)
        else:
            for nxt in cleaned_lines[i + 1:]:
                if nxt:
                    picked.append(nxt)
                    break
    for cleaned in cleaned_lines:
        if _IMPERATIVE_SHORT_RE.match(cleaned) and cleaned not in picked:
            picked.append(cleaned)
    return picked[0] if picked else None


def pin_guide(config_path, board=None, zephyr_base=None):
    """Return printable lines listing which pins must be jumpered/shorted,
    per configured test. Pin names are derived from the test's board overlay
    DTS content first (reliable across all boards/branches); the overlay
    comment text is only used as a fallback label."""
    if not zephyr_base:
        raise ValueError("Zephyr base not found; set ZEPHYR_BASE")
    raw = load_raw(config_path)
    name, cfg = select_board(raw, board)
    board_dts_name = _board_dts_name(cfg)
    lines = [f"Pin/short wiring for board '{name}' ({board_dts_name}):", ""]
    found_any = False
    for t in walk_tests(cfg):
        # Only tests wired to a loopback-style fixture need a physical short;
        # this also avoids re-processing an overlay shared by sibling tests
        # (e.g. gpio_1pin/get_direction/2pin all point at gpio_basic_api).
        if not t["test_path"] or not t["fixture"]:
            continue
        overlay = (Path(zephyr_base) / t["test_path"] / "boards"
                  / f"{board_dts_name}.overlay")
        if not overlay.exists():
            continue
        try:
            overlay_text = overlay.read_text(encoding="utf-8")
        except OSError:
            continue
        wiring = _structural_wiring(t["periph"], overlay_text)
        source = "dts"
        if not wiring:
            wiring = _extract_comment_wiring(overlay_text)
            source = "comment"
        if not wiring:
            continue
        found_any = True
        mark = "on " if t["enabled"] else "off"
        lines.append(f"[{mark}] {t['name']}  (scenario={t['scenario']})")
        try:
            rel = overlay.relative_to(zephyr_base)
        except ValueError:
            rel = overlay
        lines.append(f"      overlay: {rel}  [source: {source}]")
        lines.append(f"      {wiring}")
        lines.append("")
    if not found_any:
        lines.append("  (no test overlay under this board mentions a short/jumper"
                     " wiring; check --hw-guide for other hardware needs)")
    return lines


# --------------------------------------------------------------------------
# c/d. scenario enumeration, snapshot, diff, coverage
# --------------------------------------------------------------------------
def parse_scenarios(zephyr_base, test_path):
    """Return {scenario: meta} parsed from a test root's testcase/sample yaml.

    meta carries 'filter'/'platform_allow' hints so callers can flag scenarios
    that likely do not apply to a given board.
    """
    root = Path(zephyr_base) / test_path
    yaml_file = None
    for candidate in ("testcase.yaml", "sample.yaml"):
        if (root / candidate).exists():
            yaml_file = root / candidate
            break
    if yaml_file is None:
        return {}
    try:
        with open(yaml_file, "r", encoding="utf-8") as fp:
            data = yaml.safe_load(fp) or {}
    except (OSError, yaml.YAMLError):
        return {}
    tests = data.get("tests", {}) or {}
    out = {}
    for scen, meta in tests.items():
        meta = meta or {}
        out[scen] = {
            "filter": bool(meta.get("filter")),
            "platform_allow": bool(meta.get("platform_allow")),
            "tags": meta.get("tags", data.get("common", {}).get("tags", [])),
        }
    return out


def collect_test_paths(raw, board=None):
    """Return an ordered {test_path: periph_type} for the selected board(s)."""
    paths = {}
    boards = [select_board(raw, board)] if board else list(iter_boards(raw))
    for _name, cfg in boards:
        for t in walk_tests(cfg):
            if t["test_path"]:
                paths.setdefault(t["test_path"], t["periph"])
    return paths


def scan_snapshot(zephyr_base, config_path, board=None):
    """Return {test_path: [scenarios...]} for every configured test root."""
    raw = load_raw(config_path)
    snap = {}
    for test_path in collect_test_paths(raw, board):
        snap[test_path] = sorted(parse_scenarios(zephyr_base, test_path).keys())
    return snap


def snapshot_file(script_dir, platform):
    tag = (platform or "all").replace("/", "_")
    return Path(script_dir) / SNAPSHOT_DIR_REL / f"scenarios_{tag}.json"


def save_snapshot(path, snap):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fp:
        json.dump(snap, fp, indent=2, sort_keys=True)
        fp.write("\n")


def load_snapshot(path):
    if not Path(path).exists():
        return None
    with open(path, "r", encoding="utf-8") as fp:
        return json.load(fp)


def diff_snapshots(old, new):
    """Return {test_path: {'added':[...], 'removed':[...]}} for changed roots."""
    diff = {}
    for test_path in sorted(set(old) | set(new)):
        old_set = set(old.get(test_path, []))
        new_set = set(new.get(test_path, []))
        added = sorted(new_set - old_set)
        removed = sorted(old_set - new_set)
        if added or removed:
            diff[test_path] = {"added": added, "removed": removed}
    return diff


def coverage(zephyr_base, config_path, board=None):
    """Return coverage info per board: configured vs. available scenarios."""
    raw = load_raw(config_path)
    boards = [select_board(raw, board)] if board else list(iter_boards(raw))
    report = []
    for name, cfg in boards:
        configured = {}
        for t in walk_tests(cfg):
            if t["scenario"]:
                configured.setdefault(t["test_path"], set()).add(t["scenario"])
        entries = []
        for test_path, periph in collect_test_paths({"boards": {name: cfg}}).items():
            available = parse_scenarios(zephyr_base, test_path)
            conf = configured.get(test_path, set())
            missing = []
            for scen, meta in available.items():
                if scen in conf:
                    continue
                # Flag likely-inapplicable scenarios so gaps stay meaningful.
                note = ""
                if meta["platform_allow"]:
                    note = " (platform_allow: likely N/A)"
                elif meta["filter"]:
                    note = " (has filter: conditional)"
                missing.append(scen + note)
            stale = sorted(conf - set(available))
            entries.append({
                "periph": periph,
                "test_path": test_path,
                "available": len(available),
                "configured": sorted(conf),
                "missing": sorted(missing),
                "stale": stale,
            })
        report.append({"board": name, "platform": cfg.get("platform", ""),
                       "entries": entries})
    return report


# --------------------------------------------------------------------------
# e. negative / expect-fail discovery  (--list-negative)
# --------------------------------------------------------------------------
def _grep_expect_fail(root):
    """Return True if any C source under root uses an expect-fail macro."""
    for c in Path(root).rglob("*.c"):
        try:
            text = c.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if any(m in text for m in EXPECT_FAIL_MACROS):
            return True
    return False


def negative_scan(zephyr_base, config_path, board=None):
    """Discover negative/expect-fail scenarios and whether the config wires them.

    A scenario is treated as negative if its name or tags contain a negative
    keyword, or its test sources use a ztest expect-fail macro.
    """
    raw = load_raw(config_path)
    configured = {}
    for _name, cfg in ([select_board(raw, board)] if board else list(iter_boards(raw))):
        for t in walk_tests(cfg):
            if t["scenario"]:
                configured[t["scenario"]] = t["expect_fail"]

    found = []
    for test_path in collect_test_paths(raw, board):
        scenarios = parse_scenarios(zephyr_base, test_path)
        macro_hit = None  # lazily evaluated per test root
        for scen, meta in scenarios.items():
            name_hit = _looks_negative(scen)
            tag_hit = any(_looks_negative(tag) for tag in (meta.get("tags") or []))
            if not (name_hit or tag_hit):
                continue
            if macro_hit is None:
                macro_hit = _grep_expect_fail(Path(zephyr_base) / test_path)
            found.append({
                "scenario": scen,
                "test_path": test_path,
                "reason": "name" if name_hit else "tag",
                "expect_fail_macro": macro_hit,
                "configured": scen in configured,
                "config_expect_fail": configured.get(scen, None),
            })
    return {
        "negative_found": found,
        "configured_expect_fail": sorted(s for s, ef in configured.items() if ef),
    }
