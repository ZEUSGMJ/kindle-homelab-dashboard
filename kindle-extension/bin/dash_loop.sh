#!/bin/sh
export PATH="/usr/sbin:/sbin:/usr/bin:/bin:$PATH"

BASE=/mnt/us/extensions/kindle-dashboard
if [ ! -f "$BASE/config.sh" ]; then
    eips 2 27 "Dashboard config.sh is missing"
    exit 1
fi
. "$BASE/config.sh"
DASHBOARD_BASE_URL=${DASHBOARD_BASE_URL%/}
if [ -z "$DASHBOARD_BASE_URL" ]; then
    eips 2 27 "Set DASHBOARD_BASE_URL in config.sh"
    exit 1
fi
TIME_URL="$DASHBOARD_BASE_URL/time"
TMP_PNG=/tmp/kindle-dashboard.png
PID_FILE=/tmp/kindle-dashboard.pid
EXIT_FLAG=/tmp/kindle-dashboard.exit
READY_FLAG=/tmp/kindle-dashboard-ui-ready
LOG="$BASE/dashboard.log"
FULL_REFRESH_EVERY=${FULL_REFRESH_EVERY:-5}
# 0 disables periodic full refreshes; anything non-numeric falls back to 5.
case "$FULL_REFRESH_EVERY" in ''|*[!0-9]*) FULL_REFRESH_EVERY=5 ;; esac
COUNT=0
MONITOR_PID=""
READY_PID=""
RESTORING=0
USB_STREAK=0
EPOCH=""
DELAY=10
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
    [ "$USB_STREAK" -gt 0 ] && return
    if [ -f "$LOG" ] && [ "$(wc -c < "$LOG" 2>/dev/null)" -gt 32768 ]; then
        tail -n 100 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
    fi
    echo "$(date '+%m-%d %H:%M:%S') $*" >> "$LOG"
}

kill_group() {
    [ -n "$1" ] || return
    kill -- "-$1" 2>/dev/null || kill "$1" 2>/dev/null
}

restore_ui() {
    [ "$RESTORING" = "1" ] && return
    RESTORING=1
    trap - EXIT HUP INT TERM

    kill_group "$MONITOR_PID"
    REASON=$(cat "$EXIT_FLAG" 2>/dev/null)
    eips -c
    case "$REASON" in
        usb) eips 2 27 "USB connection detected" ;;
        power) eips 2 27 "Power press detected" ;;
        *) eips 2 27 "Dashboard exiting" ;;
    esac
    eips 2 29 "Restoring Kindle UI - please wait..."
    eips 2 31 "Do not press power again"
    rm -f "$PID_FILE" "$EXIT_FLAG" "$READY_FLAG" "$TMP_PNG.new"
    lipc-set-prop com.lab126.pillow disableEnablePillow enable 2>/dev/null

    setsid sh -c "lipc-wait-event -s 60 com.lab126.appmgrd appStarted >/dev/null 2>&1 && touch '$READY_FLAG'" &
    READY_PID=$!
    initctl start framework >/dev/null 2>&1 || /etc/init.d/framework start >/dev/null 2>&1

    WAITED=0
    while [ "$WAITED" -lt 60 ] && [ ! -f "$READY_FLAG" ]; do
        sleep 1
        WAITED=$((WAITED + 1))
    done
    kill_group "$READY_PID"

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
        setsid sh -c "dd if='$POWER_DEVICE' of=/dev/null bs=16 count=1 2>/dev/null && echo power > '$EXIT_FLAG'" &
        MONITOR_PID=$!
        log "watching physical power key on $POWER_DEVICE"
        return
    fi

    # Use powerd when a dedicated power-button input device is unavailable.
    setsid sh -c "lipc-wait-event -m com.lab126.powerd goingToScreenSaver 2>/dev/null | while read EVENT; do case \"\$EVENT\" in goingToScreenSaver*) echo power > '$EXIT_FLAG'; break ;; esac; done" &
    MONITOR_PID=$!
    log "physical power input unavailable; using powerd fallback"
}

usb_pending_exit() {
    AVAILABLE=$(lipc-get-prop com.lab126.volumd userstoreIsAvailable 2>/dev/null)
    if [ "$AVAILABLE" = "0" ]; then
        USB_STREAK=$((USB_STREAK + 1))
    else
        USB_STREAK=0
    fi
    [ "$USB_STREAK" -ge 2 ]
}

should_exit() {
    [ -f "$EXIT_FLAG" ]
}

wait_interruptibly() {
    REMAINING=$1
    ELAPSED=0
    while [ "$REMAINING" -gt 0 ]; do
        should_exit && return 1
        if [ $((ELAPSED % 5)) -eq 0 ] && usb_pending_exit; then
            echo usb > "$EXIT_FLAG"
            return 1
        fi
        sleep 1
        REMAINING=$((REMAINING - 1))
        ELAPSED=$((ELAPSED + 1))
    done
    return 0
}

sync_with_server_clock() {
    EPOCH=$(wget -q -T 5 -t 1 -O - "$TIME_URL" 2>/dev/null)
    case "$EPOCH" in
        ''|*[!0-9]*)
            EPOCH=""
            DELAY=10
            ;;
        *)
            DELAY=$((61 - EPOCH % 60))
            ;;
    esac
}

display_frame() {
    COUNT=$((COUNT + 1))
    if [ "$COUNT" -eq 1 ]; then
        eips -f -g "$TMP_PNG"
    elif [ "$FULL_REFRESH_EVERY" -gt 0 ] && [ $((COUNT % FULL_REFRESH_EVERY)) -eq 0 ]; then
        eips -f -g "$TMP_PNG"
    else
        eips -g "$TMP_PNG"
    fi
}

fetch_and_display() {
    TOKEN=${EPOCH:-$(date +%s)}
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
    sync_with_server_clock
    wait_interruptibly "$DELAY" || break
    fetch_and_display || wait_interruptibly 10 || break
done

restore_ui
trap - EXIT HUP INT TERM
exit 0
