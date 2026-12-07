import os
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import parse_qs, urlsplit

from render_dashboard import (
    DISPLAY_TZ_NAME,
    GLANCES_URL,
    ICON_DIR,
    WEATHER_ENABLED,
    font_source,
    icon_count,
    render_offline_strip_png,
    render_png,
)

HOST = os.environ.get("LISTEN_ADDRESS", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8070"))
RENDER_CACHE_SECONDS = max(0.0, float(os.environ.get("RENDER_CACHE_SECONDS", "2")))
RENDER_CONCURRENCY = max(1, int(os.environ.get("RENDER_CONCURRENCY", "2")))

IMAGE_ROUTES = {
    "/dash.png": "portrait",
    "/dash-landscape.png": "landscape",
    "/dash-landscape-kindle.png": "landscape-kindle",
}
OFFLINE_STRIP_ROUTE = "/offline-strip.png"
OFFLINE_STRIP_ORIENTATIONS = {"portrait", "landscape", "landscape-kindle"}

_render_slots = threading.BoundedSemaphore(RENDER_CONCURRENCY)
_cache_guard = threading.Lock()
_render_locks: dict[tuple, threading.Lock] = {}
_render_cache: dict[tuple, tuple[float, bytes, datetime]] = {}


def parse_battery_params(query: dict[str, list[str]]) -> tuple[Optional[int], bool]:
    """Parse ?bat=&chg= into (battery 0-100 or None, charging). Malformed input is treated as absent."""
    battery: Optional[int] = None
    raw_battery = (query.get("bat") or [None])[0]
    if raw_battery is not None and raw_battery.isdigit():
        battery = max(0, min(100, int(raw_battery)))
    charging = (query.get("chg") or [None])[0] == "1"
    return battery, charging


def render_for_request(orientation: str, battery: Optional[int], charging: bool) -> tuple[bytes, datetime]:
    cache_key = (orientation, battery, charging)
    with _cache_guard:
        request_lock = _render_locks.setdefault(cache_key, threading.Lock())

    with request_lock:
        now = time.monotonic()
        cached = _render_cache.get(cache_key)
        if cached and now - cached[0] <= RENDER_CACHE_SECONDS:
            return cached[1], cached[2]

        with _render_slots:
            png, rendered_at = render_png(orientation=orientation, battery=battery, charging=charging)
        _render_cache[cache_key] = (time.monotonic(), png, rendered_at)
        return png, rendered_at


PREVIEW_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Kindle Dashboard Preview</title>
  <style>
    :root { color-scheme: dark; font-family: system-ui, sans-serif; }
    * { box-sizing: border-box; }
    body { margin: 0; background: #171717; color: #eee; }
    header { position: sticky; top: 0; z-index: 2; display: flex; flex-wrap: wrap;
      align-items: center; gap: 12px; padding: 12px 16px; background: #242424;
      border-bottom: 1px solid #444; }
    h1 { margin: 0 12px 0 0; font-size: 17px; }
    button, select { padding: 6px 10px; border: 1px solid #666; border-radius: 5px;
      background: #333; color: #fff; }
    button:hover { background: #444; }
    #status { margin-left: auto; color: #bbb; font-size: 13px; }
    main { min-height: calc(100vh - 58px); padding: 24px; overflow: auto; text-align: center; }
    #frame { display: inline-block; line-height: 0; background: white;
      box-shadow: 0 8px 28px #000b; }
    #dashboard { display: block; image-rendering: auto; }
    @media (max-width: 700px) { #status { width: 100%; margin-left: 0; } main { padding: 12px; } }
  </style>
</head>
<body>
  <header>
    <h1>Kindle Dashboard - __LABEL__ - __WIDTH__ x __HEIGHT__</h1>
    <button id="refresh" type="button">Refresh now</button>
    <button id="pause" type="button">Pause</button>
    <a href="__OTHER_PREVIEW__">View __OTHER_LABEL__</a>
    <label>Scale
      <select id="scale">
        <option value="0.5">50%</option>
        <option value="0.75" selected>75%</option>
        <option value="1">100%</option>
      </select>
    </label>
    <span id="status">Loading...</span>
  </header>
  <main><div id="frame"><img id="dashboard" alt="Rendered Kindle dashboard"></div></main>
  <script>
    const image = document.getElementById('dashboard');
    const status = document.getElementById('status');
    const pauseButton = document.getElementById('pause');
    const scaleSelect = document.getElementById('scale');
    const dashboardWidth = __WIDTH__;
    const dashboardHeight = __HEIGHT__;
    let paused = false;
    let objectUrl = null;

    function applyScale() {
      const scale = Number(scaleSelect.value);
      image.style.width = `${dashboardWidth * scale}px`;
      image.style.height = `${dashboardHeight * scale}px`;
    }

    async function refresh() {
      if (paused || document.hidden) return;
      status.textContent = 'Rendering...';
      try {
        const response = await fetch(`__IMAGE_PATH__?preview=${Date.now()}`, { cache: 'no-store' });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const blob = await response.blob();
        const nextUrl = URL.createObjectURL(blob);
        image.onload = () => {
          if (objectUrl) URL.revokeObjectURL(objectUrl);
          objectUrl = nextUrl;
          applyScale();
        };
        image.src = nextUrl;
        const renderedAt = response.headers.get('X-Dashboard-Rendered-At');
        status.textContent = renderedAt ? `Rendered ${renderedAt}` : 'Rendered now';
      } catch (error) {
        status.textContent = `Preview failed: ${error.message}`;
      }
    }

    document.getElementById('refresh').addEventListener('click', () => {
      if (paused) { paused = false; pauseButton.textContent = 'Pause'; }
      refresh();
    });
    pauseButton.addEventListener('click', () => {
      paused = !paused;
      pauseButton.textContent = paused ? 'Resume' : 'Pause';
      if (!paused) refresh();
    });
    scaleSelect.addEventListener('change', applyScale);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
    applyScale();
    refresh();
    setInterval(refresh, 5000);
  </script>
</body>
</html>
"""


def build_preview_html(
    label: str,
    width: int,
    height: int,
    image_path: str,
    other_preview: str,
    other_label: str,
) -> bytes:
    replacements = {
        "__LABEL__": label,
        "__WIDTH__": str(width),
        "__HEIGHT__": str(height),
        "__IMAGE_PATH__": image_path,
        "__OTHER_PREVIEW__": other_preview,
        "__OTHER_LABEL__": other_label,
    }
    html = PREVIEW_TEMPLATE
    for marker, value in replacements.items():
        html = html.replace(marker, value)
    return html.encode("utf-8")


PREVIEW_HTML = build_preview_html("Portrait", 758, 1024, "/dash.png", "/preview/landscape", "landscape")
LANDSCAPE_PREVIEW_HTML = build_preview_html(
    "Landscape", 1024, 758, "/dash-landscape.png", "/preview", "portrait"
)


class DashboardHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle(self) -> None:
        try:
            super().handle()
        except ConnectionError:
            # Reloading or closing the preview drops requests that are still rendering.
            pass

    def _send_bytes(self, status: int, content_type: str, body: bytes, **headers: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self) -> None:
        split = urlsplit(self.path)
        if split.path in IMAGE_ROUTES:
            query = parse_qs(split.query)
            battery, charging = parse_battery_params(query)
            cache_key = (IMAGE_ROUTES[split.path], battery, charging)
            cached = _render_cache.get(cache_key)
            if cached:
                self._send_bytes(
                    200,
                    "image/png",
                    cached[1],
                    X_Dashboard_Rendered_At=cached[2].isoformat(),
                )
            else:
                self._send_bytes(200, "image/png", b"")
            return
        self.do_GET()

    def do_GET(self) -> None:
        split = urlsplit(self.path)
        path = split.path
        if path in ("/", "/preview"):
            self._send_bytes(200, "text/html; charset=utf-8", PREVIEW_HTML)
            return
        if path == "/preview/landscape":
            self._send_bytes(200, "text/html; charset=utf-8", LANDSCAPE_PREVIEW_HTML)
            return
        if path == "/healthz":
            self._send_bytes(200, "text/plain; charset=utf-8", b"ok\n")
            return
        if path == "/time":
            self._send_bytes(200, "text/plain; charset=utf-8", f"{int(time.time())}\n".encode())
            return
        query = parse_qs(split.query)
        if path in IMAGE_ROUTES:
            battery, charging = parse_battery_params(query)
            try:
                png, rendered_at = render_for_request(IMAGE_ROUTES[path], battery, charging)
            except Exception as exc:
                print(f"[kindle-dashboard] render failed for {path}: {exc}", flush=True)
                self._send_bytes(503, "text/plain; charset=utf-8", b"dashboard render failed\n")
                return
            self._send_bytes(
                200,
                "image/png",
                png,
                X_Dashboard_Rendered_At=rendered_at.isoformat(),
            )
            return
        if path == OFFLINE_STRIP_ROUTE:
            orientation = (query.get("o") or ["portrait"])[0]
            if orientation not in OFFLINE_STRIP_ORIENTATIONS:
                self._send_bytes(400, "text/plain; charset=utf-8", b"invalid orientation\n")
                return
            battery, charging = parse_battery_params(query)
            try:
                png = render_offline_strip_png(orientation, battery, charging)
            except Exception as exc:
                print(f"[kindle-dashboard] offline strip render failed: {exc}", flush=True)
                self._send_bytes(503, "text/plain; charset=utf-8", b"offline strip render failed\n")
                return
            self._send_bytes(200, "image/png", png)
            return
        self._send_bytes(404, "text/plain; charset=utf-8", b"not found\n")

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"[http] {self.address_string()} {fmt % args}", flush=True)


def _print_startup_banner() -> None:
    weather = "enabled" if WEATHER_ENABLED else "disabled"
    icons = icon_count()
    icon_note = f"{icons} found in {ICON_DIR}" if icons else f"NONE found in {ICON_DIR} (icons will be blank)"
    font = font_source()
    font_note = font if font != "Pillow default (DejaVu not found)" else f"{font} (bold/mono will be wrong)"
    print(
        "[kindle-dashboard] config: "
        f"glances={GLANCES_URL} tz={DISPLAY_TZ_NAME} weather={weather} "
        f"icons={icon_note} font={font_note}",
        flush=True,
    )


def main() -> None:
    _print_startup_banner()
    server = ThreadingHTTPServer((HOST, PORT), DashboardHandler)
    print(f"[kindle-dashboard] Serving on {HOST}:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("[kindle-dashboard] Stopped", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
