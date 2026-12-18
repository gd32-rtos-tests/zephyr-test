#!/usr/bin/env bash
# Copyright (c) 2026 GigaDevice Semiconductor Inc.
# SPDX-License-Identifier: Apache-2.0
#
# Run multiple boards in sequence by looping the existing, unmodified
# ./run_robot.sh single-board entry point. Does not change run_all.py or
# run_robot.sh in any way.
#
# Usage:
#   ./run_multi_board.sh <board1,board2,...> [extra run_robot.sh args...]
#
# Example:
#   ./run_multi_board.sh gd32f527i_eval,gd32f5hcr_eval --include spi
#
# Each board's Robot report is written to its own
# testout/reports/<run_id>/<board>/ directory (all boards from one invocation
# share the same <run_id>, either auto-generated or from $ROBOT_RUN_ID).
# Exit code is non-zero if any board's run fails.
set -euo pipefail

if [ $# -lt 1 ]; then
    echo "Usage: $0 <board1,board2,...> [run_robot.sh args...]" >&2
    exit 2
fi

BOARDS="$1"
shift

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN_ID="${ROBOT_RUN_ID:-$(date +%Y%m%d_%H%M%S)}"

IFS=',' read -r -a BOARD_LIST <<< "$BOARDS"

overall_status=0
for board in "${BOARD_LIST[@]}"; do
    board="$(echo "$board" | xargs)"
    [ -z "$board" ] && continue

    echo "================================================================"
    echo "=== Board: $board ==="
    echo "================================================================"
    if ! ROBOT_RUN_ID="${RUN_ID}/${board}" "$SCRIPT_DIR/run_robot.sh" --board "$board" "$@"; then
        overall_status=1
    fi
done

exit "$overall_status"
