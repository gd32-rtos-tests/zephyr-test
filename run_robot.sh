#!/usr/bin/env bash
# Copyright (c) 2026 GigaDevice Semiconductor Inc.
# SPDX-License-Identifier: Apache-2.0
#
# Convenience launcher for the GD32 Robot Framework test suite.
# Creates/uses a local .venv (robotframework + pyyaml) under zephyr_test/ so the
# suite runs self-contained. The west/twister/pyocd stack is invoked from the
# separate Zephyr venv by the library, so it does not need to be active here.
set -euo pipefail

TEST_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROBOT_DIR="$TEST_DIR/robot"
VENV_DIR="$TEST_DIR/.venv"
REPORTS_DIR_REL="testout/reports"
RUN_ID="${ROBOT_RUN_ID:-$(date +%Y%m%d_%H%M%S)}"
OUTPUT_DIR_REL="$REPORTS_DIR_REL/$RUN_ID"
cd "$TEST_DIR"

# ---- GD32 board/serial selection flags (no need to edit boards.yaml) ----
# Custom flags are consumed here and translated to env vars read by the Python
# layer (run_all.env_board_override/env_overrides). Robot-native flags such as
# --include/--test/--dryrun are collected in ROBOT_ARGS and passed through.
CONFIG_PATH="$TEST_DIR/boards/boards.yaml"
ROBOT_ARGS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --board)        export GD32_BOARD="$2"; shift 2 ;;
        --board=*)      export GD32_BOARD="${1#*=}"; shift ;;
        --serial)       export GD32_SERIAL="$2"; shift 2 ;;
        --serial=*)     export GD32_SERIAL="${1#*=}"; shift ;;
        --baud)         export GD32_BAUD="$2"; shift 2 ;;
        --baud=*)       export GD32_BAUD="${1#*=}"; shift ;;
        --opt)          export GD32_OPT="$2"; shift 2 ;;
        --opt=*)        export GD32_OPT="${1#*=}"; shift ;;
        --west-flash)   export GD32_WEST_FLASH="$2"; shift 2 ;;
        --west-flash=*) export GD32_WEST_FLASH="${1#*=}"; shift ;;
        --openocd)      export GD32_WEST_FLASH="--openocd=$2"; shift 2 ;;
        --openocd=*)    export GD32_WEST_FLASH="--openocd=${1#*=}"; shift ;;
        --serial-pty)   export GD32_SERIAL_PTY="$2"; shift 2 ;;
        --serial-pty=*) export GD32_SERIAL_PTY="${1#*=}"; shift ;;
        --config)       CONFIG_PATH="$2"; shift 2 ;;
        --config=*)     CONFIG_PATH="${1#*=}"; shift ;;
        *)              ROBOT_ARGS+=("$1"); shift ;;
    esac
done
export GD32_CONFIG="$CONFIG_PATH"

if [[ -d "$OUTPUT_DIR_REL" && -z "${ROBOT_RUN_ID:-}" ]]; then
    suffix=1
    while [[ -d "${OUTPUT_DIR_REL}_$suffix" ]]; do
        ((suffix++))
    done
    RUN_ID="${RUN_ID}_$suffix"
    OUTPUT_DIR_REL="$REPORTS_DIR_REL/$RUN_ID"
fi

# .venv is committed to the repo; only (re)create it when its python is unusable.
if [ ! -x "$VENV_DIR/bin/python" ] || ! "$VENV_DIR/bin/python" -c 'import sys' >/dev/null 2>&1; then
    echo "Creating local venv at $VENV_DIR"
    python3 -m venv --clear "$VENV_DIR"
fi

mkdir -p "$REPORTS_DIR_REL" "$OUTPUT_DIR_REL"

# Do not `source activate` and do not call bin/robot or bin/pip directly: their
# scripts hardcode the absolute path the venv was created at, which breaks when
# the committed .venv is checked out elsewhere. python itself is relocatable.
export VIRTUAL_ENV="$VENV_DIR"
export PATH="$VENV_DIR/bin:$PATH"

# Only touch the network (pip install/upgrade) when requirements.txt actually
# changed since the last successful install, or the venv is brand new. This
# avoids a PyPI round-trip (and its retry/SSL warnings on a flaky connection)
# on every single run. Set GD32_FORCE_PIP=1 to force a re-install.
REQ_FILE="$ROBOT_DIR/requirements.txt"
STAMP_FILE="$VENV_DIR/.requirements.stamp"
REQ_HASH="$(sha256sum "$REQ_FILE" | cut -d' ' -f1)"
DEPS_OK=1
"$VENV_DIR/bin/python" -c 'import robot, yaml' >/dev/null 2>&1 || DEPS_OK=0
if [[ "${GD32_FORCE_PIP:-}" == "1" || ! -f "$STAMP_FILE" || "$DEPS_OK" == "0" \
        || "$(cat "$STAMP_FILE" 2>/dev/null)" != "$REQ_HASH" ]]; then
    echo "Installing/updating Robot venv dependencies (requirements.txt changed)."
    python -m pip install --quiet --upgrade pip
    python -m pip install --quiet -r "$REQ_FILE"
    echo "$REQ_HASH" > "$STAMP_FILE"
fi

# The heavy west/twister/pyocd stack is NOT installed here; it comes from the
# host's Zephyr environment. run_all._get_venv_env() auto-discovers a venv under
# <workspace>/.venvs/* (or honours $ZEPHYR_VENV / an active $VIRTUAL_ENV). Verify
# `west` is reachable so we fail early with a clear message instead of mid-run.
if ! TEST_DIR="$TEST_DIR" python "$ROBOT_DIR/check_west.py"; then
    echo "ERROR: 'west' not found. Activate your Zephyr venv, or set" >&2
    echo "       ZEPHYR_VENV=/path/to/zephyr-venv before running." >&2
    exit 1
fi

# gd32_tests.robot provides the template cases and their display order.
# GenerateTests.py expands every enabled template into one case per opt level,
# ordered as: one opt level runs all enabled test items, then the next opt level.
# Each run is archived under the relative path testout/reports/<timestamp>/.
set +e

# Resolve the board name for the Robot report title so anyone can see
# which board was tested at a glance (report.html <title>).
RESOLVED_BOARD="${GD32_BOARD:-}"
if [ -z "$RESOLVED_BOARD" ]; then
    RESOLVED_BOARD="$(python3 -c "
import run_all, os
(_board_name, *_rest) = run_all._load_from_yaml(
    os.environ.get('GD32_CONFIG', 'boards/boards.yaml'),
    run_all.env_board_override(),
    run_all.env_overrides(),
)
print(_board_name)
")"
fi
SUITE_NAME="GD32 Tests - ${RESOLVED_BOARD}"

python -m robot \
    --prerunmodifier "$ROBOT_DIR/GenerateTests.py:$CONFIG_PATH" \
    --variable "CONFIG_FILE:$CONFIG_PATH" \
    --tagstatinclude "opt:*" \
    --name "$SUITE_NAME" \
    --reporttitle "$SUITE_NAME" \
    --outputdir "$OUTPUT_DIR_REL" \
    ${ROBOT_ARGS[@]+"${ROBOT_ARGS[@]}"} \
    "$ROBOT_DIR/gd32_tests.robot"
status=$?

# Robot Framework 7.4.2 does not populate HTML <title> tags from --reporttitle
# (it only sets window.settings.title in JS). Inject the suite name into the
# <title> tag so the board name is visible in browser tabs before JS executes.
for html_file in "$OUTPUT_DIR_REL/report.html" "$OUTPUT_DIR_REL/log.html"; do
    if [ -f "$html_file" ]; then
        sed -i "s|<title></title>|<title>${SUITE_NAME}</title>|" "$html_file"
    fi
done
set -e

echo "Robot reports saved to: $OUTPUT_DIR_REL"

exit "$status"
