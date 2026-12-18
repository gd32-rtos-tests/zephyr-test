#!/usr/bin/env python3
# Copyright (c) 2026 GigaDevice Semiconductor Inc.
# SPDX-License-Identifier: Apache-2.0
"""Inject GD32-specific optimization summary tables into Robot log.html."""

from __future__ import annotations

from collections import OrderedDict
from html import escape
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

STYLE_BEGIN = "/* GD32_OPT_SUMMARY_STYLE_BEGIN */"
STYLE_END = "/* GD32_OPT_SUMMARY_STYLE_END */"
SECTION_BEGIN = "<!-- GD32_OPT_SUMMARY_BEGIN -->"
SECTION_END = "<!-- GD32_OPT_SUMMARY_END -->"

STYLE_BLOCK = f"""
{STYLE_BEGIN}
#gd32-opt-summary {{
    margin: 0 0 1.5em 0;
}}
#gd32-opt-summary h3 {{
    margin: 0 0 0.35em 0;
}}
.gd32-opt-summary-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(22em, 1fr));
    gap: 1em;
    margin: 0 0 1.5em 0;
}}
.gd32-opt-card {{
    border: 1px solid #ccc;
    border-radius: 4px;
    padding: 0.75em;
}}
.gd32-opt-meta {{
    margin: 0 0 0.75em 0;
    color: #555;
    font-size: 0.9em;
}}
.gd32-opt-card table {{
    width: 100%;
    border-collapse: collapse;
    table-layout: auto;
}}
.gd32-opt-card th,
.gd32-opt-card td {{
    padding: 0.35em 0.45em;
    text-align: left;
    vertical-align: top;
    border-top: 1px solid #ddd;
}}
.gd32-opt-card thead th {{
    border-top: none;
}}
.gd32-status-pass {{
    color: #167d32;
    font-weight: 600;
}}
.gd32-status-fail {{
    color: #b52a1d;
    font-weight: 600;
}}
.gd32-status-skip {{
    color: #8a5a00;
    font-weight: 600;
}}
{STYLE_END}
""".strip()


def _usage() -> int:
    print("usage: postprocess_robot_log.py <report_dir>", file=sys.stderr)
    return 2


def _format_elapsed(raw_value: str | None) -> str:
    total_seconds = float(raw_value or 0.0)
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{int(hours):02d}:{int(minutes):02d}:{seconds:06.3f}"


def _strip_opt_suffix(test_name: str, opt: str) -> str:
    suffix = f" @ -{opt}"
    if test_name.endswith(suffix):
        return test_name[: -len(suffix)]
    return test_name


def _remove_block(text: str, begin: str, end: str) -> str:
    while begin in text and end in text:
        start = text.index(begin)
        stop = text.index(end, start) + len(end)
        text = text[:start] + text[stop:]
    return text


def _escape_for_js_single_quoted_string(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace("\r", "")
        .replace("\n", "\\n")
    )



def _parse_output(output_xml: Path) -> OrderedDict[str, list[dict[str, str]]]:
    tree = ET.parse(output_xml)
    root = tree.getroot()
    grouped = OrderedDict()

    for test in root.iter("test"):
        tags = [tag.text or "" for tag in test.findall("tag")]
        opt_tag = next((tag for tag in tags if tag.startswith("opt:")), None)
        opt = opt_tag.split(":", 1)[1] if opt_tag else "unknown"
        status_node = test.find("status")
        status = status_node.get("status", "UNKNOWN") if status_node is not None else "UNKNOWN"
        elapsed = _format_elapsed(status_node.get("elapsed") if status_node is not None else None)
        grouped.setdefault(opt, []).append({
            "id": test.get("id", ""),
            "name": _strip_opt_suffix(test.get("name", ""), opt),
            "status": status,
            "elapsed": elapsed,
        })

    return grouped


def _build_summary_html(grouped: OrderedDict[str, list[dict[str, str]]]) -> str:
    parts = [SECTION_BEGIN, '<div id="gd32-opt-summary">', '<h2>Optimization Summary</h2>', '<div class="gd32-opt-summary-grid">']

    for opt, tests in grouped.items():
        passed = sum(1 for test in tests if test["status"] == "PASS")
        failed = sum(1 for test in tests if test["status"] == "FAIL")
        skipped = sum(1 for test in tests if test["status"] == "SKIP")
        parts.append('<section class="gd32-opt-card">')
        parts.append(f"<h3>-{escape(opt)}</h3>")
        parts.append(
            f'<p class="gd32-opt-meta">total = {len(tests)}, pass = {passed}, fail = {failed}, skip = {skipped}</p>'
        )
        parts.append("<table>")
        parts.append("<thead><tr><th>Test Item</th><th>Status</th><th>Elapsed</th></tr></thead>")
        parts.append("<tbody>")
        for test in tests:
            status_class = test["status"].lower()
            if test["id"]:
                name_cell = f'<a href="#{escape(test["id"])}">{escape(test["name"])}</a>'
            else:
                name_cell = escape(test["name"])
            parts.append(
                "<tr>"
                f"<td>{name_cell}</td>"
                f"<td class=\"gd32-status-{escape(status_class)}\">{escape(test['status'])}</td>"
                f"<td>{escape(test['elapsed'])}</td>"
                "</tr>"
            )
        parts.append("</tbody></table></section>")

    parts.append("</div></div>")
    parts.append(SECTION_END)
    return "\n".join(parts)


def _inject_summary(log_html: Path, summary_html: str) -> None:
    content = log_html.read_text(encoding="utf-8")
    content = _remove_block(content, STYLE_BEGIN, STYLE_END)
    content = _remove_block(content, SECTION_BEGIN, SECTION_END)

    if "</style>" not in content:
        raise RuntimeError("Could not find </style> in log.html")
    content = content.replace("</style>", f"{STYLE_BLOCK}\n</style>", 1)

    anchor = "'<h2>Statistics</h2>' +"
    if anchor not in content:
        raise RuntimeError("Could not find Statistics header in log.html")
    escaped_summary = _escape_for_js_single_quoted_string(summary_html)
    replacement = f"'<h2>Statistics</h2>{escaped_summary}' +"
    content = content.replace(anchor, replacement, 1)

    log_html.write_text(content, encoding="utf-8", newline="\n")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        return _usage()

    report_dir = Path(argv[1]).resolve()
    output_xml = report_dir / "output.xml"
    log_html = report_dir / "log.html"
    if not output_xml.is_file():
        raise FileNotFoundError(output_xml)
    if not log_html.is_file():
        raise FileNotFoundError(log_html)

    grouped = _parse_output(output_xml)
    summary_html = _build_summary_html(grouped)
    _inject_summary(log_html, summary_html)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
