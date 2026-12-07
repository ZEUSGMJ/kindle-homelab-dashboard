import io
import json
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Any, Optional
from zoneinfo import ZoneInfo

import requests
from PIL import Image, ImageDraw, ImageFont

from dotenv_loader import load_dotenv
load_dotenv()

_SERVER_DIR = os.path.dirname(os.path.abspath(__file__))


def env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


DASHBOARD_TITLE = os.environ.get("DASHBOARD_TITLE", "HOMELAB").strip() or "HOMELAB"
GLANCES_URL = os.environ.get("GLANCES_URL", "http://host.docker.internal:61208/api/5").rstrip("/")
DEBUG = os.environ.get("DEBUG", "false").lower() == "true"
OUTPUT_DIR = os.environ.get("OUTPUT_DIR", os.path.join(_SERVER_DIR, "output"))
DISPLAY_TZ_NAME = os.environ.get("DISPLAY_TZ", "UTC")
try:
    DISPLAY_TZ = ZoneInfo(DISPLAY_TZ_NAME)
except Exception as exc:
    raise ValueError(f"invalid DISPLAY_TZ: {DISPLAY_TZ_NAME}") from exc

SYSTEM_DISK_LABEL = os.environ.get("SYSTEM_DISK_LABEL", "SYSTEM").strip().upper() or "SYSTEM"
SYSTEM_DISK_MOUNT = os.environ.get("SYSTEM_DISK_MOUNT", "/").strip() or "/"
MEDIA_DISK_LABEL = os.environ.get("MEDIA_DISK_LABEL", "MEDIA").strip().upper() or "MEDIA"
MEDIA_DISK_MOUNT = os.environ.get("MEDIA_DISK_MOUNT", "/mnt/media").strip() or "/mnt/media"
DISK_CONFIG = (
    (SYSTEM_DISK_LABEL, SYSTEM_DISK_MOUNT),
    (MEDIA_DISK_LABEL, MEDIA_DISK_MOUNT),
)

WEATHER_ENABLED = env_bool("WEATHER_ENABLED")
WEATHER_LOCATION = os.environ.get("WEATHER_LOCATION", "YOUR LOCATION")
WEATHER_LAT = float(os.environ.get("WEATHER_LAT", "0"))
WEATHER_LON = float(os.environ.get("WEATHER_LON", "0"))
WEATHER_TEMP_UNIT = os.environ.get("WEATHER_TEMP_UNIT", "fahrenheit")
WEATHER_WIND_UNIT = os.environ.get("WEATHER_WIND_UNIT", "mph")
DEGREE = "\N{DEGREE SIGN}"
WEATHER_TEMP_SUFFIX = f"{DEGREE}F" if WEATHER_TEMP_UNIT == "fahrenheit" else f"{DEGREE}C"
WEATHER_WIND_SUFFIX = {
    "mph": "mph",
    "kmh": "km/h",
    "ms": "m/s",
    "kn": "kn",
}.get(WEATHER_WIND_UNIT, WEATHER_WIND_UNIT)
WEATHER_CACHE_SECONDS = int(os.environ.get("WEATHER_CACHE_SECONDS", "600"))
WEATHER_RETRY_SECONDS = int(os.environ.get("WEATHER_RETRY_SECONDS", "60"))
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

WIDTH, HEIGHT = 758, 1024
MARGIN = 24
LANDSCAPE_WIDTH, LANDSCAPE_HEIGHT = 1024, 758
LANDSCAPE_MARGIN = 24

BLACK = 0
DARK = 92
MID = 145
LIGHT = 216
WHITE = 255

FONT_DIR = os.environ.get("FONT_DIR", os.path.join(_SERVER_DIR, "assets", "fonts"))
FONT_FALLBACK_DIR = "/usr/share/fonts/truetype/dejavu"
ICON_DIR = os.environ.get("ICON_DIR", os.path.join(_SERVER_DIR, "assets", "icons"))

HEADER_RULE_Y = 118
METRIC_VALUE_Y = 144
METRIC_LABEL_Y = 196
METRIC_DETAIL_Y = 220
UPTIME_Y = 249
METRIC_RULE_Y = 276
DISK_TITLE_Y = 294
DISK_ROW_Y = 334
DISK_BAR_Y = 364
DISK_RULE_Y = 410
CONTAINER_TITLE_Y = 430
CONTAINER_GRID_Y = 474
CONTAINER_ROW_H = 25
CONTAINER_ROWS = 12
CONTAINER_RULE_Y = 794
WEATHER_TOP_Y = 814
WEATHER_RULE_Y = 934
FOOTER_Y = 972

UP_STATUSES = {"running", "healthy"}

_weather_lock = threading.Lock()
_weather_cache: dict = {
    "data": None,
    "fetched_at": 0.0,
    "last_attempt": 0.0,
    "error": None,
}


def _font_candidates(name: str) -> tuple[str, ...]:
    return (os.path.join(FONT_DIR, name), os.path.join(FONT_FALLBACK_DIR, name), name)


def font_source() -> str:
    """Report which font directory will actually be used, for diagnostics."""
    for directory in (FONT_DIR, FONT_FALLBACK_DIR):
        if os.path.isfile(os.path.join(directory, "DejaVuSans.ttf")):
            return directory
    return "Pillow default (DejaVu not found)"


@lru_cache(maxsize=None)
def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for candidate in _font_candidates(name):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


@lru_cache(maxsize=None)
def font_mono(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    name = "DejaVuSansMono-Bold.ttf" if bold else "DejaVuSansMono.ttf"
    for candidate in _font_candidates(name):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def glances_get(path: str) -> Any:
    url = f"{GLANCES_URL}{path}"
    if DEBUG:
        print(f"[DEBUG] GET {url}", flush=True)
    response = requests.get(url, timeout=5)
    response.raise_for_status()
    return response.json()


# Glances 4 returns bare lists and preformatted uptime. Both API versions are supported.
def glances_items(payload: Any) -> list:
    if isinstance(payload, dict):
        payload = payload.get("data")
    return payload or []


def glances_uptime(payload: Any) -> Optional[str]:
    if isinstance(payload, dict):
        seconds = payload.get("seconds")
        return None if seconds is None else str(timedelta(seconds=int(seconds)))
    return payload


def disk_label(mount_point: str) -> Optional[str]:
    normalized = (mount_point or "").rstrip("/") or "/"
    for label, configured_mount in DISK_CONFIG:
        configured = configured_mount.rstrip("/") or "/"
        if normalized == configured:
            return label
    return None


def collect_stats() -> dict:
    stats: dict = {
        "hostname": None,
        "cpu": None,
        "mem": None,
        "mem_used": None,
        "mem_total": None,
        "temperature": None,
        "temperature_unit": "C",
        "swap": None,
        "load": None,
        "uptime": None,
        "disks": [],
        "containers": [],
        "error": None,
        "partial": False,
    }

    paths = ("/quicklook", "/system", "/uptime", "/mem", "/sensors", "/fs", "/containers")
    responses: dict[str, Any] = {}
    errors: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=len(paths), thread_name_prefix="glances") as pool:
        futures = {pool.submit(glances_get, path): path for path in paths}
        for future in as_completed(futures):
            path = futures[future]
            try:
                responses[path] = future.result()
            except Exception as exc:
                errors[path] = str(exc)
                if DEBUG:
                    print(f"[DEBUG] {path} failed: {exc}", flush=True)

    quick = responses.get("/quicklook") or {}
    stats["cpu"] = quick.get("cpu")
    stats["mem"] = quick.get("mem")
    stats["swap"] = quick.get("swap")
    stats["load"] = quick.get("load")

    system = responses.get("/system") or {}
    stats["hostname"] = system.get("hr_name") or system.get("hostname")
    stats["uptime"] = glances_uptime(responses.get("/uptime"))

    memory = responses.get("/mem") or {}
    stats["mem"] = memory.get("percent", stats["mem"])
    stats["mem_used"] = memory.get("used")
    stats["mem_total"] = memory.get("total")

    try:
        sensors = glances_items(responses.get("/sensors"))
        temperature = select_system_temperature(sensors)
        if temperature:
            stats["temperature"] = temperature.get("value")
            stats["temperature_unit"] = temperature.get("unit") or "C"
    except Exception as exc:
        if DEBUG:
            print(f"[DEBUG] sensors failed: {exc}", flush=True)

    try:
        filesystems = glances_items(responses.get("/fs"))
        by_label: dict = {}
        for entry in filesystems:
            label = disk_label(entry.get("mnt_point", ""))
            if label:
                by_label.setdefault(label, entry)
        stats["disks"] = [
            by_label[label] for label, _ in DISK_CONFIG if label in by_label
        ]
    except Exception as exc:
        if DEBUG:
            print(f"[DEBUG] filesystems failed: {exc}", flush=True)

    try:
        containers = glances_items(responses.get("/containers"))
        stats["containers"] = [
            {"name": item.get("name"), "status": item.get("status")}
            for item in containers
        ]
        stats["containers"].sort(key=lambda item: (item.get("name") or "").lower())
    except Exception as exc:
        if DEBUG:
            print(f"[DEBUG] containers failed: {exc}", flush=True)

    if errors:
        stats["partial"] = bool(responses)
        stats["error"] = "; ".join(f"{path}: {message}" for path, message in sorted(errors.items()))
    return stats


def select_system_temperature(sensors: list[dict]) -> Optional[dict]:
    """Prefer a CPU package sensor, falling back to the hottest CPU core."""
    preferred_labels = ("package id 0", "cpu package", "tctl", "tdie")
    by_label = {
        str(sensor.get("label") or "").lower(): sensor
        for sensor in sensors
        if sensor.get("value") is not None
    }
    for label in preferred_labels:
        if label in by_label:
            return by_label[label]

    cores = [
        sensor
        for sensor in sensors
        if str(sensor.get("label") or "").lower().startswith("core ")
        and sensor.get("value") is not None
    ]
    if cores:
        return max(cores, key=lambda sensor: float(sensor["value"]))
    return None


def weather_condition(code: int) -> str:
    if code == 0:
        return "Clear"
    if code in (1, 2):
        return "Partly cloudy"
    if code == 3:
        return "Overcast"
    if code in (45, 48):
        return "Fog"
    if code in (51, 53, 55, 56, 57):
        return "Drizzle"
    if code in (61, 63, 65, 66, 67, 80, 81, 82):
        return "Rain"
    if code in (71, 73, 75, 77, 85, 86):
        return "Snow"
    if code in (95, 96, 99):
        return "Thunderstorm"
    return "Unknown"


def weather_icon_name(code: int, is_day: bool = True) -> str:
    if code == 0:
        return "sun" if is_day else "moon"
    if code in (1, 2):
        return "cloud-sun" if is_day else "cloud-moon"
    if code == 3:
        return "cloud"
    if code in (45, 48):
        return "cloud-fog"
    if code in (51, 53, 55, 56, 57):
        return "cloud-drizzle"
    if code in (61, 63, 65, 66, 67, 80, 81, 82):
        return "cloud-rain"
    if code in (71, 73, 75, 77, 85, 86):
        return "cloud-snow"
    if code in (95, 96, 99):
        return "cloud-lightning"
    return "cloud"


def _first(values: Any) -> Any:
    return values[0] if isinstance(values, list) and values else None


def _weather_code(source: dict, key: str = "weather_code") -> int:
    value = source.get(key)
    return int(value) if value is not None else -1


def collect_weather() -> dict:
    """Return cached weather without allowing external failures to break rendering."""
    if not WEATHER_ENABLED:
        return {"location": WEATHER_LOCATION, "disabled": True, "stale": False, "error": None}

    now = time.monotonic()
    with _weather_lock:
        cached = _weather_cache["data"]
        age = now - _weather_cache["fetched_at"] if cached else 0.0
        if cached and age < WEATHER_CACHE_SECONDS:
            return {**cached, "stale": False, "age_seconds": int(age), "error": None}

        since_attempt = now - _weather_cache["last_attempt"]
        if _weather_cache["last_attempt"] and since_attempt < WEATHER_RETRY_SECONDS:
            if cached:
                return {
                    **cached,
                    "stale": True,
                    "age_seconds": int(age),
                    "error": _weather_cache["error"],
                }
            return {
                "location": WEATHER_LOCATION,
                "stale": False,
                "error": _weather_cache["error"] or "weather unavailable",
            }

        _weather_cache["last_attempt"] = now

    try:
        response = requests.get(
            OPEN_METEO_URL,
            params={
                "latitude": WEATHER_LAT,
                "longitude": WEATHER_LON,
                "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,is_day",
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "temperature_unit": WEATHER_TEMP_UNIT,
                "wind_speed_unit": WEATHER_WIND_UNIT,
                "timezone": "auto",
                "forecast_days": 1,
            },
            timeout=5,
        )
        response.raise_for_status()
        payload = response.json()
        current = payload.get("current") or {}
        daily = payload.get("daily") or {}
        code = _weather_code(current)
        weather = {
            "location": WEATHER_LOCATION,
            "temperature": current.get("temperature_2m"),
            "apparent_temperature": current.get("apparent_temperature"),
            "weather_code": code,
            "condition": weather_condition(code),
            "is_day": current.get("is_day") != 0,
            "wind_speed": current.get("wind_speed_10m"),
            "high": _first(daily.get("temperature_2m_max")),
            "low": _first(daily.get("temperature_2m_min")),
            "precip_probability": _first(daily.get("precipitation_probability_max")),
        }
        with _weather_lock:
            _weather_cache.update({"data": weather, "fetched_at": now, "error": None})
        return {**weather, "stale": False, "age_seconds": 0, "error": None}
    except Exception as exc:
        error = str(exc)
        with _weather_lock:
            _weather_cache["error"] = error
        if DEBUG:
            print(f"[DEBUG] collect_weather failed: {error}", flush=True)
        if cached:
            return {**cached, "stale": True, "age_seconds": int(age), "error": error}
        return {"location": WEATHER_LOCATION, "stale": False, "error": error}


def icon_count() -> int:
    try:
        return len([f for f in os.listdir(ICON_DIR) if f.endswith(".png")])
    except OSError:
        return 0


@lru_cache(maxsize=128)
def _icon_mask(name: str, size: int) -> Optional[Image.Image]:
    path = os.path.join(ICON_DIR, f"{name}.png")
    try:
        source = Image.open(path).convert("RGBA")
        source = source.resize((size, size), Image.Resampling.LANCZOS)
        return source.getchannel("A")
    except Exception as exc:
        if DEBUG:
            print(f"[DEBUG] icon unavailable {name}: {exc}", flush=True)
        return None


def draw_icon(image: Image.Image, name: str, x: int, y: int, size: int, tone: int = BLACK) -> bool:
    mask = _icon_mask(name, size)
    if mask is None:
        return False
    ink = Image.new("L", (size, size), tone)
    image.paste(ink, (int(x), int(y)), mask)
    return True


def text_width(draw: ImageDraw.ImageDraw, text: str, face: ImageFont.FreeTypeFont) -> int:
    left, _, right, _ = draw.textbbox((0, 0), text, font=face)
    return right - left


def draw_icon_label(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    icon_name: str,
    label: str,
    face: ImageFont.FreeTypeFont,
    icon_size: int = 18,
    gap: int = 7,
    tone: int = BLACK,
) -> int:
    drawn = draw_icon(image, icon_name, x, y, icon_size, tone)
    text_x = x + (icon_size + gap if drawn else 0)
    draw.text((text_x, y - 1), label, font=face, fill=tone)
    return text_x + text_width(draw, label, face)


def draw_centered_icon_label(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    center_x: int,
    y: int,
    icon_name: str,
    label: str,
    face: ImageFont.FreeTypeFont,
    icon_size: int = 16,
    gap: int = 6,
) -> None:
    width = text_width(draw, label, face)
    has_icon = _icon_mask(icon_name, icon_size) is not None
    total = width + (icon_size + gap if has_icon else 0)
    x = int(center_x - total / 2)
    if has_icon:
        draw_icon(image, icon_name, x, y, icon_size)
        x += icon_size + gap
    draw.text((x, y - 1), label, font=face, fill=BLACK)


def draw_rule(draw: ImageDraw.ImageDraw, y: int, width: int = WIDTH, margin: int = MARGIN) -> None:
    draw.line([(margin, y), (width - margin, y)], fill=LIGHT, width=1)


def draw_bar(draw: ImageDraw.ImageDraw, x: int, y: int, width: int, height: int, percent: float) -> None:
    draw.rectangle([x, y, x + width, y + height], outline=LIGHT, width=1)
    fill_width = max(0, min(width - 2, round((width - 2) * float(percent) / 100.0)))
    if fill_width:
        draw.rectangle([x + 1, y + 1, x + fill_width, y + height - 1], fill=BLACK)


def draw_battery(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    right: int,
    center_y: int,
    battery: int,
    charging: bool,
    face: ImageFont.FreeTypeFont,
) -> int:
    """Draw a right-anchored battery gauge and return its left edge."""
    label = f"{battery}%"
    _, top, _, bottom = draw.textbbox((0, 0), label, font=face)
    draw.text((right, center_y - (top + bottom) // 2), label, font=face, fill=BLACK, anchor="ra")

    body_width, body_height, inset = 30, 16, 4
    x = right - text_width(draw, label, face) - 10 - body_width
    y = center_y - body_height // 2
    draw.rounded_rectangle([x, y, x + body_width - 1, y + body_height - 1], radius=3, outline=BLACK, width=2)
    draw.rectangle([x + body_width, center_y - 3, x + body_width + 1, center_y + 2], fill=BLACK)
    level = round((body_width - 2 * inset) * battery / 100)
    if level:
        draw.rectangle([x + inset, y + inset, x + inset + level - 1, y + body_height - inset - 1], fill=BLACK)

    if charging:
        x -= 20
        draw_icon(image, "zap", x, center_y - 8, 16, BLACK)
    return x


def draw_header_clock(
    draw: ImageDraw.ImageDraw,
    right: int,
    y: int,
    now: datetime,
    face: ImageFont.FreeTypeFont,
) -> None:
    time_label = now.strftime("%H:%M")
    draw.text((right, y), time_label, font=face, fill=BLACK, anchor="ra")

    date_label = now.strftime("%a, %b %d").upper().replace(" 0", " ")
    date_right = right - text_width(draw, time_label, face) - 18
    draw.text((date_right, y), date_label, font=face, fill=BLACK, anchor="ra")


def draw_footer(
    draw: ImageDraw.ImageDraw,
    image: Image.Image,
    width: int,
    margin: int,
    y: int,
    now: datetime,
    f_footer: ImageFont.FreeTypeFont,
) -> None:
    draw.text(
        (margin, y),
        now.strftime("updated %Y-%m-%d %H:%M:%S"),
        font=f_footer,
        fill=DARK,
    )
    footer_label = "POWER: exit dashboard"
    footer_width = text_width(draw, footer_label, f_footer)
    footer_icon_size = 14
    footer_x = width - margin - footer_width - footer_icon_size - 6
    draw_icon(image, "power", footer_x, y, footer_icon_size, DARK)
    draw.text((footer_x + footer_icon_size + 6, y), footer_label, font=f_footer, fill=DARK)


def format_percent(value: Any) -> str:
    if value is None:
        return "--"
    return f"{float(value):.0f}%"


def format_load(value: Any) -> str:
    if value is None:
        return "--"
    return f"{float(value):.1f}"


def format_weather_value(value: Any, suffix: str = "") -> str:
    if value is None:
        return "--"
    return f"{float(value):.0f}{suffix}"


def format_memory(used: Any, total: Any, percent: Any = None) -> str:
    if used is None or total is None:
        return "-- / -- GiB"
    gib = 1024 ** 3
    detail = f"{float(used) / gib:.1f} / {float(total) / gib:.1f} GiB"
    if percent is not None:
        detail += f" ({float(percent):.0f}%)"
    return detail


def format_temperature(value: Any, unit: Any = "C") -> str:
    if value is None:
        return "--"
    return f"{float(value):.0f}{DEGREE}{unit or 'C'}"


def format_disk_capacity(disk: dict) -> str:
    gib = 1024 ** 3
    used_gib = float(disk.get("used") or 0) / gib
    size_gib = float(disk.get("size") or 0) / gib
    free_gib = max(0.0, size_gib - used_gib)
    return f"{free_gib:.0f} GiB Free ({used_gib:.0f}/{size_gib:.0f} GiB)"


def fit_text(draw: ImageDraw.ImageDraw, value: str, face: ImageFont.FreeTypeFont, width: int) -> str:
    if text_width(draw, value, face) <= width:
        return value
    shortened = value
    while shortened and text_width(draw, shortened + "...", face) > width:
        shortened = shortened[:-1]
    return shortened + "..." if shortened else "..."


def container_is_up(item: dict) -> bool:
    return str(item.get("status") or "").lower() in UP_STATUSES


def visible_containers(
    containers: list[dict], columns: int, rows: int, now: datetime
) -> tuple[list[dict], Optional[str]]:
    capacity = columns * rows
    pinned = [item for item in containers if not container_is_up(item)]
    scrolling = [item for item in containers if container_is_up(item)]
    if len(containers) <= capacity:
        return pinned + scrolling, None
    # Pinning needs at least one free row, or the rest of the list could never appear.
    if len(pinned) > capacity - columns:
        pinned, scrolling = [], pinned + scrolling
    space = capacity - len(pinned)
    # Moving by whole rows keeps names in the same column.
    step = space // columns * columns
    last_start = math.ceil((len(scrolling) - space) / columns) * columns
    pages = 1 + math.ceil(last_start / step)
    # The Kindle fetches once a minute, so the clock can pick the page without server state.
    page = int(now.timestamp() // 60) % pages
    start = min(page * step, last_start)
    return pinned + scrolling[start:start + space], f"Page {page + 1} of {pages}"


def glances_notice(stats: dict) -> Optional[str]:
    if not stats.get("error"):
        return None
    return "Some stats unavailable" if stats.get("partial") else "Glances unavailable"


def render(
    stats: dict,
    now: Optional[datetime] = None,
    weather: Optional[dict] = None,
    battery: Optional[int] = None,
    charging: bool = False,
) -> Image.Image:
    image = Image.new("L", (WIDTH, HEIGHT), color=WHITE)
    draw = ImageDraw.Draw(image)
    now = now or datetime.now(DISPLAY_TZ)
    weather = weather or {"location": WEATHER_LOCATION, "error": "weather unavailable"}

    f_title = font(34, bold=True)
    f_header = font(15)
    f_battery = font(16, bold=True)
    f_metric = font(40, bold=True)
    f_metric_label = font(14, bold=True)
    f_metric_detail = font(13, bold=True)
    f_uptime = font(15)
    f_section = font(22, bold=True)
    f_disk_label = font(14, bold=True)
    f_disk_value = font(14)
    f_container = font_mono(14)
    f_weather_title = font(18, bold=True)
    f_weather_detail = font(13)
    f_temperature = font(32, bold=True)
    f_footer = font(12)

    draw.text((MARGIN, 24), DASHBOARD_TITLE, font=f_title, fill=BLACK)
    draw_header_clock(draw, WIDTH - MARGIN, 24, now, f_title)
    hostname_width = WIDTH - 2 * MARGIN
    if battery is not None:
        # Long dates leave no room for the battery beside the clock in portrait.
        hostname_width = draw_battery(image, draw, WIDTH - MARGIN, 88, battery, charging, f_battery) - MARGIN - 16
    hostname = stats.get("hostname") or "unknown host"
    draw.text((MARGIN, 78), fit_text(draw, hostname, f_header, hostname_width), font=f_header, fill=BLACK)
    draw_rule(draw, HEADER_RULE_Y)

    metric_width = (WIDTH - 2 * MARGIN) / 5
    metrics = [
        ("CPU", stats.get("cpu"), "cpu", format_percent),
        ("MEM", stats.get("mem"), "memory-stick", format_percent),
        (
            "TEMP",
            stats.get("temperature"),
            "thermometer",
            lambda value: format_temperature(value, stats.get("temperature_unit")),
        ),
        ("LOAD", stats.get("load"), "gauge", format_load),
        ("SWAP", stats.get("swap"), "refresh-cw", format_percent),
    ]
    for index, (label, value, icon_name, formatter) in enumerate(metrics):
        center_x = int(MARGIN + metric_width * index + metric_width / 2)
        draw.text((center_x, METRIC_VALUE_Y), formatter(value), font=f_metric, fill=BLACK, anchor="ma")
        draw_centered_icon_label(
            image, draw, center_x, METRIC_LABEL_Y, icon_name, label, f_metric_label, icon_size=16
        )
        if label == "MEM":
            memory = format_memory(stats.get("mem_used"), stats.get("mem_total"), stats.get("mem"))
            draw.text((center_x, METRIC_DETAIL_Y), memory, font=f_metric_detail, fill=DARK, anchor="ma")

    uptime = stats.get("uptime") or "--"
    draw_icon_label(image, draw, MARGIN, UPTIME_Y, "clock-3", f"Uptime: {uptime}", f_uptime, 17)
    notice = glances_notice(stats)
    if notice:
        draw.text((WIDTH - MARGIN, UPTIME_Y + 1), notice, font=f_metric_detail, fill=DARK, anchor="ra")
    draw_rule(draw, METRIC_RULE_Y)

    draw_icon_label(image, draw, MARGIN, DISK_TITLE_Y, "hard-drive", "DISK", f_section, 22, 9)
    disk_gap = 20
    disk_width = (WIDTH - 2 * MARGIN - disk_gap) // 2
    disk_by_label = {disk_label(item.get("mnt_point", "")): item for item in stats.get("disks", [])}
    for index, (label, _) in enumerate(DISK_CONFIG):
        x = MARGIN + index * (disk_width + disk_gap)
        disk = disk_by_label.get(label)
        if disk:
            percent = float(disk.get("percent") or 0.0)
            draw.text((x, DISK_ROW_Y), f"{label} ({percent:.0f}%)", font=f_disk_label, fill=BLACK)
            value = format_disk_capacity(disk)
            draw.text((x + disk_width, DISK_ROW_Y), value, font=f_disk_value, fill=BLACK, anchor="ra")
            draw_bar(draw, x, DISK_BAR_Y, disk_width, 18, percent)
        else:
            draw.text((x, DISK_ROW_Y), label, font=f_disk_label, fill=BLACK)
            draw.text((x + disk_width, DISK_ROW_Y), "--", font=f_disk_value, fill=DARK, anchor="ra")
            draw_bar(draw, x, DISK_BAR_Y, disk_width, 18, 0)
    draw_rule(draw, DISK_RULE_Y)

    containers = stats.get("containers", [])
    up_count = sum(1 for item in containers if container_is_up(item))
    title_right = draw_icon_label(
        image, draw, MARGIN, CONTAINER_TITLE_Y, "container", "CONTAINERS", f_section, 22, 9
    )
    draw.text(
        (WIDTH - MARGIN, CONTAINER_TITLE_Y),
        f"{up_count}/{len(containers)} up",
        font=f_section,
        fill=BLACK,
        anchor="ra",
    )

    columns = 3
    column_gap = 14
    column_width = (WIDTH - 2 * MARGIN - column_gap * (columns - 1)) // columns
    visible, page_label = visible_containers(containers, columns, CONTAINER_ROWS, now)
    if page_label:
        draw.text((title_right + 12, CONTAINER_TITLE_Y + 7), page_label, font=f_disk_value, fill=DARK)
    for index, item in enumerate(visible):
        column = index % columns
        row = index // columns
        x = MARGIN + column * (column_width + column_gap)
        y = CONTAINER_GRID_Y + row * CONTAINER_ROW_H
        is_up = container_is_up(item)
        tone = BLACK if is_up else DARK
        icon_name = "activity" if is_up else "minus"
        draw_icon(image, icon_name, x, y, 18, tone)
        name = item.get("name") or "?"
        name = fit_text(draw, name, f_container, column_width - 25)
        draw.text((x + 25, y - 1), name, font=f_container, fill=tone)
    draw_rule(draw, CONTAINER_RULE_Y)

    code = _weather_code(weather)
    is_day = weather.get("is_day") != 0
    condition_icon = weather_icon_name(code, is_day)
    draw_icon(image, condition_icon, MARGIN, WEATHER_TOP_Y + 4, 48)
    weather_x = MARGIN + 62
    location = (weather.get("location") or WEATHER_LOCATION).upper()
    if weather.get("temperature") is None:
        draw.text((weather_x, WEATHER_TOP_Y + 6), location, font=f_weather_title, fill=BLACK)
        status = "Weather disabled" if weather.get("disabled") else "Weather unavailable"
        draw.text((weather_x, WEATHER_TOP_Y + 36), status, font=f_weather_detail, fill=DARK)
    else:
        condition = weather.get("condition") or "Unknown"
        stale = "  STALE" if weather.get("stale") else ""
        temperature = format_weather_value(weather.get("temperature"), WEATHER_TEMP_SUFFIX)
        title_width = WIDTH - MARGIN - text_width(draw, temperature, f_temperature) - 20 - weather_x
        draw.text(
            (weather_x, WEATHER_TOP_Y + 5),
            fit_text(draw, f"{location}  {condition}{stale}", f_weather_title, title_width),
            font=f_weather_title,
            fill=BLACK,
        )

        detail_y = WEATHER_TOP_Y + 40
        cursor = weather_x
        details = [
            ("thermometer", f"Feels {format_weather_value(weather.get('apparent_temperature'), DEGREE)}"),
            ("cloud-rain", f"Rain {format_weather_value(weather.get('precip_probability'), '%')}"),
            ("wind", f"{format_weather_value(weather.get('wind_speed'))} {WEATHER_WIND_SUFFIX}"),
        ]
        for icon_name, label in details:
            cursor = draw_icon_label(
                image, draw, cursor, detail_y, icon_name, label, f_weather_detail, 15, 5, DARK
            ) + 13

        draw.text((WIDTH - MARGIN, WEATHER_TOP_Y), temperature, font=f_temperature, fill=BLACK, anchor="ra")
        high = format_weather_value(weather.get("high"), DEGREE)
        low = format_weather_value(weather.get("low"), DEGREE)
        draw.text(
            (WIDTH - MARGIN, WEATHER_TOP_Y + 43),
            f"H {high}  L {low}",
            font=f_weather_detail,
            fill=DARK,
            anchor="ra",
        )
    draw_rule(draw, WEATHER_RULE_Y)

    draw_footer(draw, image, WIDTH, MARGIN, FOOTER_Y, now, f_footer)

    return image


def render_landscape(
    stats: dict,
    now: Optional[datetime] = None,
    weather: Optional[dict] = None,
    battery: Optional[int] = None,
    charging: bool = False,
) -> Image.Image:
    width, height, margin = LANDSCAPE_WIDTH, LANDSCAPE_HEIGHT, LANDSCAPE_MARGIN
    image = Image.new("L", (width, height), color=WHITE)
    draw = ImageDraw.Draw(image)
    now = now or datetime.now(DISPLAY_TZ)
    weather = weather or {"location": WEATHER_LOCATION, "error": "weather unavailable"}

    f_title = font(34, bold=True)
    f_header = font(14)
    f_battery = font(19, bold=True)
    f_metric = font(38, bold=True)
    f_metric_label = font(14, bold=True)
    f_metric_detail = font(13, bold=True)
    f_section = font(21, bold=True)
    f_container = font_mono(14)
    f_rail_title = font(16, bold=True)
    f_rail_detail = font(13)
    f_temperature = font(34, bold=True)
    f_disk_label = font(14, bold=True)
    f_disk_value = font(11)
    f_footer = font(12)

    draw.text((margin, 18), DASHBOARD_TITLE, font=f_title, fill=BLACK)
    hostname = stats.get("hostname") or "unknown host"
    draw.text((margin, 65), fit_text(draw, hostname, f_header, 650), font=f_header, fill=BLACK)
    clock_right = width - margin
    if battery is not None:
        divider_x = draw_battery(image, draw, clock_right, 37, battery, charging, f_battery) - 16
        draw.line([(divider_x, 24), (divider_x, 49)], fill=DARK, width=1)
        clock_right = divider_x - 16
    draw_header_clock(draw, clock_right, 17, now, f_title)
    uptime = stats.get("uptime") or "--"
    uptime_width = text_width(draw, f"Uptime: {uptime}", f_header)
    uptime_x = width - margin - uptime_width - 22
    draw_icon(image, "clock-3", uptime_x, 64, 16)
    draw.text((uptime_x + 22, 63), f"Uptime: {uptime}", font=f_header, fill=BLACK)
    draw_rule(draw, 96, width, margin)

    metric_top = 108
    metric_width = (width - 2 * margin) / 5
    metrics = [
        ("CPU", stats.get("cpu"), "cpu", format_percent),
        ("MEM", stats.get("mem"), "memory-stick", format_percent),
        (
            "TEMP",
            stats.get("temperature"),
            "thermometer",
            lambda value: format_temperature(value, stats.get("temperature_unit")),
        ),
        ("LOAD", stats.get("load"), "gauge", format_load),
        ("SWAP", stats.get("swap"), "refresh-cw", format_percent),
    ]
    for index, (label, value, icon_name, formatter) in enumerate(metrics):
        center_x = int(margin + metric_width * index + metric_width / 2)
        draw.text((center_x, metric_top), formatter(value), font=f_metric, fill=BLACK, anchor="ma")
        draw_centered_icon_label(
            image, draw, center_x, metric_top + 48, icon_name, label, f_metric_label, icon_size=16
        )
        if label == "MEM":
            draw.text(
                (center_x, metric_top + 73),
                format_memory(stats.get("mem_used"), stats.get("mem_total"), stats.get("mem")),
                font=f_metric_detail,
                fill=DARK,
                anchor="ma",
            )
        if index:
            divider_x = int(margin + metric_width * index)
            draw.line([(divider_x, 118), (divider_x, 203)], fill=LIGHT, width=1)
    notice = glances_notice(stats)
    if notice:
        draw.text((width - margin, 202), notice, font=f_metric_detail, fill=DARK, anchor="ra")
    draw_rule(draw, 220, width, margin)

    left_x = margin
    left_width = 646
    rail_divider_x = 690
    rail_x = 714
    rail_right = width - margin
    section_y = 242
    draw.line([(rail_divider_x, section_y), (rail_divider_x, 682)], fill=LIGHT, width=1)

    containers = stats.get("containers", [])
    up_count = sum(1 for item in containers if container_is_up(item))
    title_right = draw_icon_label(image, draw, left_x, section_y, "container", "CONTAINERS", f_section, 22, 9)
    draw.text(
        (left_x + left_width, section_y),
        f"{up_count}/{len(containers)} up",
        font=f_section,
        fill=BLACK,
        anchor="ra",
    )

    columns, rows = 3, 9
    column_gap = 14
    column_width = (left_width - column_gap * (columns - 1)) // columns
    grid_y, row_height = 290, 41
    visible, page_label = visible_containers(containers, columns, rows, now)
    if page_label:
        draw.text((title_right + 12, section_y + 6), page_label, font=f_header, fill=DARK)
    for index, item in enumerate(visible):
        column = index % columns
        row = index // columns
        x = left_x + column * (column_width + column_gap)
        y = grid_y + row * row_height
        is_up = container_is_up(item)
        tone = BLACK if is_up else DARK
        draw_icon(image, "activity" if is_up else "minus", x, y, 18, tone)
        name = fit_text(draw, item.get("name") or "?", f_container, column_width - 25)
        draw.text((x + 25, y - 1), name, font=f_container, fill=tone)

    location = (weather.get("location") or WEATHER_LOCATION).upper()
    code = _weather_code(weather)
    is_day = weather.get("is_day") != 0
    draw_icon(image, weather_icon_name(code, is_day), rail_x, section_y + 1, 42)
    weather_text_x = rail_x + 54
    draw.text(
        (weather_text_x, section_y + 1),
        fit_text(draw, location, f_rail_title, rail_right - weather_text_x),
        font=f_rail_title,
        fill=BLACK,
    )

    if weather.get("temperature") is None:
        status = "Weather disabled" if weather.get("disabled") else "Weather unavailable"
        draw.text((weather_text_x, section_y + 25), status, font=f_rail_detail, fill=DARK)
    else:
        condition = weather.get("condition") or "Unknown"
        stale = "  STALE" if weather.get("stale") else ""
        draw.text((weather_text_x, section_y + 25), f"{condition}{stale}", font=f_rail_detail, fill=BLACK)

        temperature = format_weather_value(weather.get("temperature"), WEATHER_TEMP_SUFFIX)
        draw.text((rail_x, section_y + 72), temperature, font=f_temperature, fill=BLACK)
        high = format_weather_value(weather.get("high"), DEGREE)
        low = format_weather_value(weather.get("low"), DEGREE)
        draw.text((rail_x, section_y + 116), f"H {high}  L {low}", font=f_rail_detail, fill=DARK)

        details = [
            ("thermometer", f"Feels {format_weather_value(weather.get('apparent_temperature'), DEGREE)}"),
            ("cloud-rain", f"Rain {format_weather_value(weather.get('precip_probability'), '%')}"),
            ("wind", f"Wind {format_weather_value(weather.get('wind_speed'))} {WEATHER_WIND_SUFFIX}"),
        ]
        detail_y = section_y + 72
        for icon_name, label in details:
            draw_icon_label(
                image, draw, rail_x + 112, detail_y, icon_name, label, f_rail_detail, 16, 7, DARK
            )
            detail_y += 30

    draw.line([(rail_x, 410), (rail_right, 410)], fill=LIGHT, width=1)

    draw_icon_label(image, draw, rail_x, 430, "hard-drive", "DISK", f_section, 22, 9)
    disk_by_label = {disk_label(item.get("mnt_point", "")): item for item in stats.get("disks", [])}
    for index, (label, _) in enumerate(DISK_CONFIG):
        disk = disk_by_label.get(label)
        y = 478 + index * 87
        if disk:
            percent = float(disk.get("percent") or 0.0)
            draw.text((rail_x, y), f"{label} ({percent:.0f}%)", font=f_disk_label, fill=BLACK)
            value = format_disk_capacity(disk)
            draw.text((rail_right, y), value, font=f_disk_value, fill=BLACK, anchor="ra")
            draw_bar(draw, rail_x, y + 28, rail_right - rail_x, 18, percent)
        else:
            draw.text((rail_x, y), label, font=f_disk_label, fill=BLACK)
            draw.text((rail_right, y), "--", font=f_disk_value, fill=DARK, anchor="ra")
            draw_bar(draw, rail_x, y + 28, rail_right - rail_x, 18, 0)

    draw_rule(draw, 698, width, margin)
    draw_footer(draw, image, width, margin, 721, now, f_footer)

    return image


def render_landscape_for_kindle(
    stats: dict,
    now: Optional[datetime] = None,
    weather: Optional[dict] = None,
    battery: Optional[int] = None,
    charging: bool = False,
) -> Image.Image:
    """Rotate landscape clockwise for the portrait PW2 framebuffer.

    The resulting frame is viewed with the Kindle's power button on the right.
    """
    return render_landscape(stats, now, weather, battery, charging).rotate(-90, expand=True)


OFFLINE_STRIP_HEIGHT = 64


def render_offline_strip(
    orientation: str,
    since_label: str,
    battery: Optional[int] = None,
    charging: bool = False,
) -> Image.Image:
    """Render a small 'OFFLINE since HH:MM' band, pre-rotated to match `orientation`.

    Sized and positioned to sit over the footer band of the matching full-dashboard
    render, so the Kindle can `eips -g` it at a fixed offset over a retained frame.
    """
    width, margin = (WIDTH, MARGIN) if orientation == "portrait" else (LANDSCAPE_WIDTH, LANDSCAPE_MARGIN)
    image = Image.new("L", (width, OFFLINE_STRIP_HEIGHT), color=WHITE)
    draw = ImageDraw.Draw(image)
    f_label = font(16, bold=True)

    draw_rule(draw, 0, width, margin)
    draw.text((margin, 20), f"OFFLINE since {since_label}", font=f_label, fill=BLACK)

    if battery is not None:
        draw_battery(image, draw, width - margin, 30, battery, charging, f_label)

    if orientation == "landscape-kindle":
        image = image.rotate(-90, expand=True)
    return image


def render_png(
    now: Optional[datetime] = None,
    orientation: str = "portrait",
    battery: Optional[int] = None,
    charging: bool = False,
) -> tuple[bytes, datetime]:
    rendered_at = now or datetime.now(DISPLAY_TZ)
    # Fetch concurrently so the timeouts overlap instead of adding up.
    # The Kindle's own download timeout is only 10 seconds.
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="collect") as pool:
        stats_future = pool.submit(collect_stats)
        weather_future = pool.submit(collect_weather)
        stats = stats_future.result()
        weather = weather_future.result()
    if DEBUG:
        print(f"[DEBUG] stats: {json.dumps(stats, default=str)}", flush=True)
        print(f"[DEBUG] weather: {json.dumps(weather, default=str)}", flush=True)
    if orientation == "portrait":
        image = render(stats, rendered_at, weather, battery, charging)
    elif orientation == "landscape":
        image = render_landscape(stats, rendered_at, weather, battery, charging)
    elif orientation == "landscape-kindle":
        image = render_landscape_for_kindle(stats, rendered_at, weather, battery, charging)
    else:
        raise ValueError(f"unsupported orientation: {orientation}")
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue(), rendered_at


def render_offline_strip_png(orientation: str, battery: Optional[int] = None, charging: bool = False) -> bytes:
    since_label = datetime.now(DISPLAY_TZ).strftime("%H:%M")
    image = render_offline_strip(orientation, since_label, battery, charging)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def main() -> None:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    png, rendered_at = render_png()
    print(f"[kindle-dashboard] Rendering at {rendered_at.isoformat()}", flush=True)
    temporary = os.path.join(OUTPUT_DIR, "dash.png.tmp")
    final = os.path.join(OUTPUT_DIR, "dash.png")
    with open(temporary, "wb") as output:
        output.write(png)
    os.replace(temporary, final)
    print(f"[kindle-dashboard] Wrote {final}", flush=True)


if __name__ == "__main__":
    main()
