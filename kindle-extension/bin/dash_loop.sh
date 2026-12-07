#!/bin/sh

export PATH="/usr/sbin:/sbin:/usr/bin:/bin:$PATH"

BASE=/mnt/us/extensions/kindle-dashboard
LOG="$BASE/dashboard.log"

TMP_PNG=/tmp/kindle-dashboard.png
STRIP_PNG=/tmp/kindle-dashboard-offline.png
PID_FILE=/tmp/kindle-dashboard.pid
EXIT_FLAG=/tmp/kindle-dashboard.exit
READY_FLAG=/tmp/kindle-dashboard-ui-ready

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

FULL_REFRESH_EVERY=${FULL_REFRESH_EVERY:-5}
OFFLINE_STRIP_EVERY=${OFFLINE_STRIP_EVERY:-5}
OFFLINE_AFTER_FAILURES=${OFFLINE_AFTER_FAILURES:-2}

case "$FULL_REFRESH_EVERY" in
    ''|*[!0-9]*) FULL_REFRESH_EVERY=5 ;;
esac

case "$OFFLINE_STRIP_EVERY" in
    ''|*[!0-9]*) OFFLINE_STRIP_EVERY=5 ;;
esac

case "$OFFLINE_AFTER_FAILURES" in
    ''|*[!0-9]*) OFFLINE_AFTER_FAILURES=2 ;;
esac

TIME_URL="$DASHBOARD_BASE_URL/time"
MODE=${1:-portrait}

case "$MODE" in
    landscape)
        URL="$DASHBOARD_BASE_URL/dash-landscape-kindle.png"
        STRIP_ORIENTATION=landscape-kindle
        ;;
    *)
        MODE=portrait
        URL="$DASHBOARD_BASE_URL/dash.png"
        STRIP_ORIENTATION=portrait
        ;;
esac

COUNT=0
FAIL_STREAK=0
USB_STREAK=0
SHOWING_OFFLINE=0
RESTORING=0

MONITOR_PID=""
READY_PID=""
EPOCH=""
DELAY=10

log() {
    # The log is on the storage that USB mode takes over.
    [ "$USB_STREAK" -gt 0 ] && return

    if [ -f "$LOG" ] && [ "$(wc -c < "$LOG" 2>/dev/null)" -gt 32768 ]; then
        tail -n 100 "$LOG" > "$LOG.tmp" &&
            mv "$LOG.tmp" "$LOG"
    fi

    echo "$(date '+%m-%d %H:%M:%S') $*" >> "$LOG"
}

read_battery() {
    for file in \
        /sys/devices/system/*_battery/*_battery0/battery_capacity \
        /sys/class/power_supply/*/capacity
    do
        [ -r "$file" ] || continue

        value=$(tr -dc '0-9' < "$file" 2>/dev/null)

        if [ -n "$value" ]; then
            echo "$value"
            return
        fi
    done

    value=$(lipc-get-prop com.lab126.powerd battLevel 2>/dev/null |
        tr -dc '0-9')

    if [ -n "$value" ]; then
        echo "$value"
        return
    fi

    gasgauge-info -c 2>/dev/null | tr -dc '0-9'
}

read_charging() {
    for file in /sys/devices/system/*_charger/*_charger0/charging; do
        [ -r "$file" ] || continue

        value=$(tr -dc '0-9' < "$file" 2>/dev/null)

        if [ -n "$value" ]; then
            [ "$value" -gt 0 ] && echo 1 || echo 0
            return
        fi
    done

    for file in /sys/class/power_supply/*/status; do
        [ -r "$file" ] || continue

        case "$(cat "$file" 2>/dev/null)" in
            Charging|Full)
                echo 1
                return
                ;;
            Discharging|"Not charging")
                echo 0
                return
                ;;
        esac
    done

    value=$(lipc-get-prop com.lab126.powerd isCharging 2>/dev/null |
        tr -dc '0-9')

    [ "$value" = "1" ] && echo 1 || echo 0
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

kill_group() {
    [ -n "$1" ] || return

    kill -- "-$1" 2>/dev/null ||
        kill "$1" 2>/dev/null
}

restore_ui() {
    [ "$RESTORING" = "1" ] && return

    RESTORING=1
    trap - EXIT HUP INT TERM

    kill_group "$MONITOR_PID"

    reason=$(cat "$EXIT_FLAG" 2>/dev/null)

    eips -c

    case "$reason" in
        usb)   eips 2 27 "USB connection detected" ;;
        power) eips 2 27 "Power press detected" ;;
        *)     eips 2 27 "Dashboard exiting" ;;
    esac

    eips 2 29 "Restoring Kindle UI..."
    eips 2 31 "Do not press power again"

    rm -f "$PID_FILE" "$EXIT_FLAG" "$READY_FLAG" "$TMP_PNG.new"

    lipc-set-prop com.lab126.pillow disableEnablePillow enable 2>/dev/null

    setsid sh -c '
        lipc-wait-event -s 60 com.lab126.appmgrd appStarted \
            >/dev/null 2>&1 && touch "$1"
    ' sh "$READY_FLAG" &

    READY_PID=$!

    initctl start framework >/dev/null 2>&1 ||
        /etc/init.d/framework start >/dev/null 2>&1

    waited=0

    while [ "$waited" -lt 60 ] && [ ! -f "$READY_FLAG" ]; do
        sleep 1
        waited=$((waited + 1))
    done

    kill_group "$READY_PID"

    # Repeat the Home request to repaint reliably after a slow framework start.
    sleep 2
    lipc-set-prop com.lab126.appmgrd start app://com.lab126.booklet.home 2>/dev/null
    sleep 4
    lipc-set-prop com.lab126.appmgrd start app://com.lab126.booklet.home 2>/dev/null

    lipc-set-prop com.lab126.powerd preventScreenSaver 0 2>/dev/null

    rm -f "$READY_FLAG"

    log "dashboard stopped; Kindle UI ready after ${waited}s"
}

on_exit() {
    code=$?

    restore_ui
    exit "$code"
}

start_power_monitor() {
    power_device=""

    for event_path in /sys/class/input/event*; do
        [ -e "$event_path" ] || continue

        device_name=$(cat "$event_path/device/name" 2>/dev/null)

        case "$device_name" in
            *onkey*|*gpio-keys*)
                power_device="/dev/input/${event_path##*/}"
                break
                ;;
        esac
    done

    if [ -n "$power_device" ]; then
        # The Paperwhite 2 uses 16-byte ARM input_event structures.
        setsid sh -c '
            dd if="$1" of=/dev/null bs=16 count=1 2>/dev/null &&
                echo power > "$2"
        ' sh "$power_device" "$EXIT_FLAG" &

        MONITOR_PID=$!

        log "watching physical power key on $power_device"
        return
    fi

    setsid sh -c '
        lipc-wait-event -m com.lab126.powerd goingToScreenSaver 2>/dev/null |
            while read event; do
                case "$event" in
                    goingToScreenSaver*)
                        echo power > "$1"
                        break
                        ;;
                esac
            done
    ' sh "$EXIT_FLAG" &

    MONITOR_PID=$!

    log "physical power input unavailable; using powerd fallback"
}

usb_pending_exit() {
    available=$(lipc-get-prop com.lab126.volumd userstoreIsAvailable 2>/dev/null)

    if [ "$available" = "0" ]; then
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
    remaining=$1
    elapsed=0

    while [ "$remaining" -gt 0 ]; do
        should_exit && return 1

        if [ $((elapsed % 5)) -eq 0 ] && usb_pending_exit; then
            echo usb > "$EXIT_FLAG"
            return 1
        fi

        sleep 1

        remaining=$((remaining - 1))
        elapsed=$((elapsed + 1))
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
            # Fetch just after the minute changes so the displayed time is current.
            DELAY=$((61 - EPOCH % 60))
            ;;
    esac
}

display_frame() {
    COUNT=$((COUNT + 1))

    if [ "$COUNT" -eq 1 ] || [ "$1" = "force" ]; then
        eips -f -g "$TMP_PNG"
    elif [ "$FULL_REFRESH_EVERY" -gt 0 ] &&
        [ $((COUNT % FULL_REFRESH_EVERY)) -eq 0 ]
    then
        eips -f -g "$TMP_PNG"
    else
        eips -g "$TMP_PNG"
    fi
}

fetch_offline_strip() {
    strip_url="$DASHBOARD_BASE_URL/offline-strip.png?o=$STRIP_ORIENTATION&bat=$1&chg=$2"

    download_image "$strip_url" "$STRIP_PNG" ||
        log "offline strip fetch failed"
}

show_offline_indicator() {
    [ "$SHOWING_OFFLINE" = "1" ] && return

    SHOWING_OFFLINE=1

    if [ -s "$STRIP_PNG" ]; then
        case "$MODE" in
            landscape)
                eips -g "$STRIP_PNG" -x 0 -y 0
                ;;
            *)
                eips -g "$STRIP_PNG" -x 0 -y 950
                ;;
        esac
    else
        eips 1 39 " OFFLINE - host unreachable                    "
    fi

    log "offline indicator shown after $FAIL_STREAK failed fetches"
}

fetch_and_display() {
    token=${EPOCH:-$(date +%s)}
    battery=$(read_battery)
    charging=$(read_charging)

    frame_url="$URL?t=$token&bat=$battery&chg=$charging"

    if ! download_image "$frame_url" "$TMP_PNG"; then
        log "dashboard fetch failed; retaining last frame"

        FAIL_STREAK=$((FAIL_STREAK + 1))

        if [ "$FAIL_STREAK" -ge "$OFFLINE_AFTER_FAILURES" ]; then
            show_offline_indicator
        fi

        return 1
    fi

    FAIL_STREAK=0

    if [ "$SHOWING_OFFLINE" = "1" ]; then
        SHOWING_OFFLINE=0
        display_frame force
    else
        display_frame
    fi

    if [ "$OFFLINE_STRIP_EVERY" -gt 0 ] &&
        [ $((COUNT % OFFLINE_STRIP_EVERY)) -eq 0 ]
    then
        fetch_offline_strip "$battery" "$charging"
    fi

    return 0
}

trap on_exit EXIT HUP INT TERM

echo $$ > "$PID_FILE"

# An offline strip from an earlier run can have the wrong time or orientation.
rm -f "$EXIT_FLAG" "$STRIP_PNG"

log "$MODE dashboard loop started as pid $$"

lipc-set-prop com.lab126.powerd preventScreenSaver 1 2>/dev/null
lipc-set-prop com.lab126.pillow disableEnablePillow disable 2>/dev/null

initctl stop framework >/dev/null 2>&1 ||
    /etc/init.d/framework stop >/dev/null 2>&1

sleep 3

# The start script already downloaded the first frame.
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
