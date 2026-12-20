#!/bin/sh
set -u
: "${PROJECTOR_SCRIPT:?trusted host projector script required}"
: "${PROJECTOR_CONFIG:?root-owned projection config required}"
CURRENT=""
cleanup() { [ -z "$CURRENT" ] || { kill "$CURRENT" 2>/dev/null || true; wait "$CURRENT" 2>/dev/null || true; }; exit 0; }
trap cleanup TERM INT
while :; do
  python3 -B "$PROJECTOR_SCRIPT" --config "$PROJECTOR_CONFIG" &
  CURRENT=$!; wait "$CURRENT" || true; CURRENT=""
  sleep "${PROJECTOR_INTERVAL:-20}" &
  CURRENT=$!; wait "$CURRENT" || true; CURRENT=""
done
