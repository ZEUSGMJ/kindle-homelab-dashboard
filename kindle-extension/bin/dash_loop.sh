#!/bin/sh
export PATH="/usr/sbin:/sbin:/usr/bin:/bin:$PATH"

BASE=/mnt/us/extensions/kindle-dashboard
. "$BASE/config.sh"
DASHBOARD_BASE_URL=${DASHBOARD_BASE_URL%/}
TIME_URL="$DASHBOARD_BASE_URL/time"
TMP_PNG=/tmp/kindle-dashboard.png
PID_FILE=/tmp/kindle-dashboard.pid
EXIT_FLAG=/tmp/kindle-dashboard.exit
READY_FLAG=/tmp/kindle-dashboard-ui-ready
LOG="$BASE/dashboard.log"
FULL_REFRESH_EVERY=${FULL_REFRESH_EVERY:-5}
COUNT=0
MONITOR_PID=""
READY_PID=""
RESTORING=0
MODE=${1:-portrait}

case "$MODE" in
    portrait)
        URL="$DASHBOARD_BASE_URL/dash.png"
        ;;
    landscape)
        URL="$DASHBOARD_BASE_URL/dash-landscape-kindle.png"
        ;;
    *)
        URL="$DASHBOARD_BASE_URL/dash.png"
        MODE=portrait
        ;;
esac

log() {
    # Avoid writing to the userstore while USB storage is mounted by a computer.
    AVAILABLE=$(lipc-get-prop com.lab126.volumd userstoreIsAvailable 2>/dev/null)
    [ "$AVAILABLE" = "0" ] && return
    if [ -f "$LOG" ] && [ "$(wc -c < "$LOG" 2>/dev/null)" -gt 32768 ]; then
        tail -n 100 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
    fi
    echo "$(date '+%m-%d %H:%M:%S') $*" >> "$LOG"
}

restore_ui() {
    [ "$RESTORING" = "1" ] && return
    RESTORING=1
    trap - EXIT HUP INT TERM

    [ -n "$MONITOR_PID" ] && kill "$MONITOR_PID" 2>/dev/null
    if [ -f "$EXIT_FLAG" ]; then
        eips -c
        eips 2 27 "Power press detected"
        eips 2 29 "Restoring Kindle UI - please wait..."
        eips 2 31 "Do not press power again"
    fi
    rm -f "$PID_FILE" "$EXIT_FLAG" "$READY_FLAG" "$TMP_PNG.new"
    lipc-set-prop com.lab126.pillow disableEnablePillow enable 2>/dev/null

    (lipc-wait-event -s 60 com.lab126.appmgrd appStarted >/dev/null 2>&1 && touch "$READY_FLAG") &
    READY_PID=$!
    initctl start framework >/dev/null 2>&1 || /etc/init.d/framework start >/dev/null 2>&1

    WAITED=0
    while [ "$WAITED" -lt 60 ] && [ ! -f "$READY_FLAG" ]; do
        sleep 1
        WAITED=$((WAITED + 1))
    done
    [ -n "$READY_PID" ] && kill "$READY_PID" 2>/dev/null

    # Repeat the Home request to repaint reliably after a slow framework start.
    sleep 2
    lipc-set-prop com.lab126.appmgrd start app://com.lab126.booklet.home 2>/dev/null
    sleep 4
    lipc-set-prop com.lab126.appmgrd start app://com.lab126.booklet.home 2>/dev/null

    lipc-set-prop com.lab126.powerd preventScreenSaver 0 2>/dev/null
    rm -f "$READY_FLAG"
    log "dashboard stopped; Kindle UI ready after ${WAITED}s"
}

on_exit() {
    CODE=$?
    restore_ui
    exit "$CODE"
}

start_power_monitor() {
    POWER_DEVICE=""
    for EVENT_PATH in /sys/class/input/event*; do
        [ -e "$EVENT_PATH" ] || continue
        DEVICE_NAME=$(cat "$EVENT_PATH/device/name" 2>/dev/null)
        case "$DEVICE_NAME" in
            *onkey*|*gpio-keys*)
                POWER_DEVICE="/dev/input/${EVENT_PATH##*/}"
                break
                ;;
        esac
    done

    if [ -n "$POWER_DEVICE" ]; then
        # A 32-bit ARM input_event is 16 bytes on the tested Paperwhite 2.
        (dd if="$POWER_DEVICE" of=/dev/null bs=16 count=1 2>/dev/null && touch "$EXIT_FLAG") &
        MONITOR_PID=$!
        log "watching physical power key on $POWER_DEVICE"
        return
    fi

    # Use powerd when a dedicated power-button input device is unavailable.
    lipc-wait-event -m com.lab126.powerd goingToScreenSaver 2>/dev/null | while read EVENT; do
        case "$EVENT" in goingToScreenSaver*) touch "$EXIT_FLAG"; break ;; esac
    done &
    MONITOR_PID=$!
    log "physical power input unavailable; using powerd fallback"
}

usb_connected() {
    AVAILABLE=$(lipc-get-prop com.lab126.volumd userstoreIsAvailable 2>/dev/null)
    [ "$AVAILABLE" = "0" ] || return 1
    sleep 2
    AVAILABLE=$(lipc-get-prop com.lab126.volumd userstoreIsAvailable 2>/dev/null)
    [ "$AVAILABLE" = "0" ]
}

should_exit() {
    [ -f "$EXIT_FLAG" ] && return 0
    usb_connected && return 0
    return 1
}

wait_interruptibly() {
    REMAINING=$1
    while [ "$REMAINING" -gt 0 ]; do
        should_exit && return 1
        sleep 1
        REMAINING=$((REMAINING - 1))
    done
    return 0
}

seconds_to_next_minute() {
    EPOCH=$(wget -q -T 5 -t 1 -O - "$TIME_URL" 2>/dev/null)
    case "$EPOCH" in
        ''|*[!0-9]*)
            echo 10
            ;;
        *)
            SECOND=$((EPOCH % 60))
            # Fetch just after the server minute changes.
            echo $((61 - SECOND))
            ;;
    esac
}

display_frame() {
    COUNT=$((COUNT + 1))
    if [ $((COUNT % FULL_REFRESH_EVERY)) -eq 0 ]; then
        eips -f -g "$TMP_PNG"
    else
        eips -g "$TMP_PNG"
    fi
}

fetch_and_display() {
    TOKEN=$(wget -q -T 5 -t 1 -O - "$TIME_URL" 2>/dev/null)
    case "$TOKEN" in ''|*[!0-9]*) TOKEN=$(date +%s) ;; esac
    if wget -q -T 10 -t 1 -O "$TMP_PNG.new" "$URL?t=$TOKEN" && [ -s "$TMP_PNG.new" ]; then
        mv "$TMP_PNG.new" "$TMP_PNG"
        display_frame
        return 0
    fi
    rm -f "$TMP_PNG.new"
    log "dashboard fetch failed; retaining last frame"
    return 1
}

trap on_exit EXIT HUP INT TERM
echo $$ > "$PID_FILE"
rm -f "$EXIT_FLAG"
log "$MODE dashboard loop started as pid $$"

lipc-set-prop com.lab126.powerd preventScreenSaver 1 2>/dev/null
lipc-set-prop com.lab126.pillow disableEnablePillow disable 2>/dev/null

initctl stop framework >/dev/null 2>&1 || /etc/init.d/framework stop >/dev/null 2>&1
sleep 3

# The start script downloaded the initial frame before stopping the framework.
display_frame
start_power_monitor

while true; do
    DELAY=$(seconds_to_next_minute)
    wait_interruptibly "$DELAY" || break
    should_exit && break
    fetch_and_display || wait_interruptibly 10 || break
done

restore_ui
trap - EXIT HUP INT TERM
exit 0
