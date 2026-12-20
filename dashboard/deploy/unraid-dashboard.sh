#!/bin/sh
set -eu
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
CONFIG=${CODEX_DASHBOARD_CONFIG:-/boot/config/codex-dashboard.env}
RUNTIME=${CODEX_DASHBOARD_RUNTIME:-/var/run/codex-dashboard}
PIDFILE="$RUNTIME/projector.pid"
LOGFILE="${CODEX_DASHBOARD_LOG:-/var/log/codex-dashboard-projector.log}"
case "${1:-}" in
  start)
    mkdir -p "$RUNTIME" "$(dirname "$LOGFILE")"
    if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then exit 0; fi
    rm -f "$PIDFILE"
    CODEX_DASHBOARD_CONFIG="$CONFIG" CODEX_DASHBOARD_RUNTIME="$RUNTIME" CODEX_DASHBOARD_LOG="$LOGFILE" nohup "$0" _run >>"$LOGFILE" 2>&1 &
    echo $! > "$PIDFILE"
    ;;
  _run)
    set -a; . "$CONFIG"; set +a
    PROJECTOR_PID=""
    cleanup() {
      [ -z "$PROJECTOR_PID" ] || { kill "$PROJECTOR_PID" 2>/dev/null || true; wait "$PROJECTOR_PID" 2>/dev/null || true; }
      rm -f "$PIDFILE"
      exit 0
    }
    trap cleanup TERM INT
    "$SCRIPT_DIR/project-loop.sh" & PROJECTOR_PID=$!
    wait "$PROJECTOR_PID" || true
    cleanup
    ;;
  stop)
    [ -f "$PIDFILE" ] || exit 0
    PID=$(cat "$PIDFILE")
    kill -TERM "$PID" 2>/dev/null || true
    n=0
    while [ -f "$PIDFILE" ] && [ "$(cat "$PIDFILE")" = "$PID" ] && kill -0 "$PID" 2>/dev/null && [ "$n" -lt 10 ]; do sleep 1; n=$((n+1)); done
    if [ -f "$PIDFILE" ] && [ "$(cat "$PIDFILE")" = "$PID" ] && kill -0 "$PID" 2>/dev/null; then kill -KILL "$PID" 2>/dev/null || true; fi
    rm -f "$PIDFILE"
    ;;
  status)
    if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then echo running; else echo stopped; exit 1; fi
    ;;
  update-once)
    set -a; . "$CONFIG"; set +a
    exec "${DASHBOARD_UPDATE_SCRIPT:-$SCRIPT_DIR/update.sh}"
    ;;
  *) echo "usage: $0 {start|stop|status|update-once}" >&2; exit 2 ;;
esac
