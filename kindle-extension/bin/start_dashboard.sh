#!/bin/sh
export PATH="/usr/sbin:/sbin:/usr/bin:/bin:$PATH"

BASE=/mnt/us/extensions/kindle-dashboard
LOOP="$BASE/bin/dash_loop.sh"
PID_FILE=/tmp/kindle-dashboard.pid
TMP_PNG=/tmp/kindle-dashboard.png
LOG="$BASE/dashboard.log"
MODE=${1:-portrait}

if [ ! -f "$BASE/config.sh" ]; then
    eips 3 20 "Dashboard config.sh is missing"
    exit 1
fi
. "$BASE/config.sh"
DASHBOARD_BASE_URL=${DASHBOARD_BASE_URL%/}
if [ -z "$DASHBOARD_BASE_URL" ]; then
    eips 3 20 "Set DASHBOARD_BASE_URL in config.sh"
    exit 1
fi

case "$MODE" in
    portrait)
        URL="$DASHBOARD_BASE_URL/dash.png"
        ;;
    landscape)
        URL="$DASHBOARD_BASE_URL/dash-landscape-kindle.png"
        ;;
    *)
        echo "$(date '+%m-%d %H:%M:%S') start failed: unsupported dashboard mode '$MODE'" >> "$LOG"
        exit 1
        ;;
esac

log() {
    echo "$(date '+%m-%d %H:%M:%S') $*" >> "$LOG"
}

if [ -s "$PID_FILE" ]; then
    PID=$(cat "$PID_FILE" 2>/dev/null)
    if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
        log "start ignored: dashboard already running as pid $PID"
        exit 0
    fi
    rm -f "$PID_FILE"
fi

# Confirm a complete frame is available before stopping the native UI.
TOKEN=$(date +%s)
if ! wget -q -T 10 -t 1 -O "$TMP_PNG.new" "$URL?start=$TOKEN" || [ ! -s "$TMP_PNG.new" ]; then
    rm -f "$TMP_PNG.new"
    log "start failed: dashboard server is unavailable"
    eips 3 20 "Dashboard unavailable - Kindle UI left running"
    exit 1
fi
mv "$TMP_PNG.new" "$TMP_PNG"

# Detach from KUAL's process tree before the loop stops the framework.
setsid sh "$LOOP" "$MODE" >/dev/null 2>&1 </dev/null &
log "$MODE launch requested"

WAITED=0
while [ "$WAITED" -lt 10 ]; do
    if [ -s "$PID_FILE" ]; then
        log "$MODE dashboard running as pid $(cat "$PID_FILE" 2>/dev/null)"
        exit 0
    fi
    sleep 1
    WAITED=$((WAITED + 1))
done
log "start warning: dashboard loop has not written $PID_FILE after ${WAITED}s"
exit 0
