#!/usr/bin/env bash
# Run the lightweight test subset locally without the full dependency set.
#
#   scripts/run_tests_local.sh            # run tests, never installs anything
#   scripts/run_tests_local.sh --install  # pip install the minimal deps first
#   scripts/run_tests_local.sh --help
#
# TZ=UTC is forced: sandboxes exporting TZ=LCL-8 make tzlocal (APScheduler /
# cron manager) raise
#   ZoneInfoNotFoundError: tzlocal() does not support non-zoneinfo timezones
# Tests outside this set need the full dependency set (mcp, fastapi, ...) → CI.
set -euo pipefail
ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

INSTALL=false
for arg in "$@"; do
  case "$arg" in
    --install) INSTALL=true ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

if [[ "$INSTALL" == true ]]; then
  echo "==> installing minimal deps (pytest pytest-asyncio aiosqlite)"
  if [[ -z "${VIRTUAL_ENV:-}" ]]; then
    echo "    hint: create a venv first (python3 -m venv .venv && . .venv/bin/activate)" >&2
  fi
  python3 -m pip install pytest pytest-asyncio aiosqlite
fi

export TESTING="${TESTING:-true}"
export TZ=UTC
export PYTHONUNBUFFERED=1

TARGETS=(tests/newhuman)
UNIT_TARGETS=(
  tests/unit/test_context_budget.py
  tests/unit/test_fact_ledger.py
  tests/unit/test_reply_guard.py
  tests/unit/test_group_transcript.py
  tests/unit/test_session_identity.py
)
# Only add unit files that exist; --continue-on-collection-errors below keeps
# files whose imports need the full dependency set from aborting the run.
for f in "${UNIT_TARGETS[@]}"; do
  [[ -f "$f" ]] && TARGETS+=("$f")
done

python3 -m pytest "${TARGETS[@]}" -q -p no:cacheprovider --continue-on-collection-errors
