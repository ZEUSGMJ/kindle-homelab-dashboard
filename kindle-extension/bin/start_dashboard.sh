#!/bin/sh

export PATH="/usr/sbin:/sbin:/usr/bin:/bin:$PATH"

BASE=/mnt/us/extensions/kindle-dashboard
LOOP="$BASE/bin/dash_loop.sh"
LOG="$BASE/dashboard.log"

TMP_PNG=/tmp/kindle-dashboard.png
PID_FILE=/tmp/kindle-dashboard.pid

MODE=${1:-portrait}

log() {
    echo "$(date '+%m-%d %H:%M:%S') $*" >> "$LOG"
}

download_image() {
    if wget -q -T 10 -t 1 -O "$2.new" "$1" &&
        [ -s "$2.new" ] &&
        mv "$2.new" "$2"
    then
        return 0
    fi

    rm -f "$2.new"
    return 1
}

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
        log "start failed: unsupported dashboard mode '$MODE'"
        exit 1
        ;;
esac

if [ -s "$PID_FILE" ]; then
    PID=$(cat "$PID_FILE" 2>/dev/null)

    if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
        log "start ignored: dashboard already running as pid $PID"
        exit 0
    fi

    rm -f "$PID_FILE"
fi

# Fetch the initial frame before stopping the Kindle framework.
ATTEMPT=0
STARTED=0

while [ "$ATTEMPT" -lt 3 ]; do
    ATTEMPT=$((ATTEMPT + 1))

    if download_image "$URL?start=$(date +%s)" "$TMP_PNG"; then
        STARTED=1
        break
    fi

    log "start attempt $ATTEMPT failed: dashboard server is unavailable"
    [ "$ATTEMPT" -lt 3 ] && sleep 10
done

if [ "$STARTED" -ne 1 ]; then
    log "start failed after $ATTEMPT attempts: dashboard server is unavailable"
    eips 3 20 "Dashboard unavailable - Kindle UI left running"
    exit 1
fi

# Detach from KUAL so the loop survives framework shutdown.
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
