#!/bin/sh
set -eu
: "${PROJECTOR_SCRIPT:?trusted host projector script required}"
: "${PROJECTOR_CONFIG:?root-owned projection config required}"
while :; do
  python3 -B "$PROJECTOR_SCRIPT" --config "$PROJECTOR_CONFIG" || true
  sleep 20
done
