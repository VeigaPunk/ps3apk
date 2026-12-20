#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
#
# Runs the ARM64 JIT/cache checks that need no commercial files:
#   1. host unit tests under tests/arm64/unit (when present and runnable);
#   2. static publication-order regression checks;
#   3. the ARM64 instruction-cache probe on an attached adb device (physical or translated
#      emulator). No device/NDK reports BLOCKED (exit 77) rather than passing silently.
#
# Exit: 0 all runnable checks passed, 1 a check failed, 77 a required device check is blocked
# (and no check failed).

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
status=0
blocked=0

echo "== host unit tests =="
UNIT_RUN="${ROOT_DIR}/tests/arm64/unit/run.sh"
if [[ -x "${UNIT_RUN}" ]]; then
	if "${UNIT_RUN}"; then
		echo "UNIT: PASS"
	else
		echo "UNIT: FAIL"
		status=1
	fi
else
	echo "UNIT: BLOCKED (tests/arm64/unit/run.sh not present)"
	blocked=1
fi

echo "== publication order invariants =="
if python3 "${SCRIPT_DIR}/check_publication_order.py"; then
	echo "INVARIANTS: PASS"
else
	echo "INVARIANTS: FAIL"
	status=1
fi

echo "== ARM64 instruction-cache probe =="
"${SCRIPT_DIR}/run_icache_probe.sh"
rc=$?
if [[ ${rc} -eq 0 ]]; then
	echo "ICACHE: PASS"
elif [[ ${rc} -eq 77 ]]; then
	echo "ICACHE: BLOCKED"
	blocked=1
else
	echo "ICACHE: FAIL (rc=${rc})"
	status=1
fi

if [[ ${status} -ne 0 ]]; then
	exit 1
fi
if [[ ${blocked} -ne 0 ]]; then
	echo "ARM64_CHECKS result=BLOCKED (a device check could not run)"
	exit 77
fi
echo "ARM64_CHECKS result=PASS"
exit 0
