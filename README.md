# Kindle Homelab Dashboard

A high-contrast homelab status dashboard rendered as grayscale PNGs for a jailbroken Kindle. The server reads an existing Glances REST API, optionally adds Open-Meteo weather, and serves portrait and landscape layouts. A KUAL extension fetches the appropriate image, keeps minute updates aligned with the server, and restores the Kindle interface when the power button is pressed.

![Landscape dashboard](images/dashboard-landscape.png)

## What you need

- A reachable [Glances](https://nicolargo.github.io/glances/) web server using API v4
- For the display: a jailbroken Kindle with KUAL and Wi-Fi access to the dashboard server
- **Either** Docker Engine with Docker Compose (recommended, matches production exactly)
  **or** Python 3.12+ for running the server directly (see [Native development](#native-development))

The Kindle Paperwhite 2 (6th generation, 758×1024) is the tested device. Other KUAL-capable Kindles may work, but their framebuffer orientation, power input, and firmware services can differ. In particular, the power-button monitor reads the 16-byte `input_event` structure of 32-bit ARM firmware; on a 64-bit device the structure is 24 bytes, that read fails, and the power button will not exit the dashboard.

This project does not jailbreak the Kindle. Use the current device-specific instructions at the [Kindle Modding Wiki](https://kindlemodding.org/) before installing this extension.

## Start the server

Clone or download the project, then create your local configuration:

```sh
cp .env.example .env
```

On PowerShell:

```powershell
Copy-Item .env.example .env
```

At minimum, set `GLANCES_URL` in `.env`. The URL must include `/api/4`:

```dotenv
GLANCES_URL=http://192.0.2.20:61208/api/4
DISPLAY_TZ=America/Los_Angeles
```

### Quick start (Docker)

```sh
docker compose up -d --build
```

Open `http://localhost:8070/preview` for portrait or `http://localhost:8070/preview/landscape` for landscape. The server starts even if Glances is unavailable and renders placeholders until metrics can be collected.

Verify Glances separately if metrics remain unavailable:

```sh
curl http://192.0.2.20:61208/api/4/quicklook
curl http://192.0.2.20:61208/api/4/containers
```

The containers endpoint requires Glances to have access to the Docker socket. Filesystem values depend on which host paths are visible to Glances; configure the dashboard mount points to match the `mnt_point` values returned by `/api/4/fs`.

### Fast dev loop (Docker)

The default `docker compose up -d --build` bakes source into the image, so every code
change needs a full rebuild. For faster iteration, layer on the dev overlay, which
bind-mounts `server/` into the container so a restart (not a rebuild) picks up changes:

```sh
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d
# edit server/*.py, then:
docker compose -f docker-compose.yml -f docker-compose.dev.yml restart
```

This also turns on `DEBUG=true` and relaxes the read-only filesystem the production
config uses. Plain `docker compose up -d --build` (no `-f` flags) still gives you the
production-hardened config. The overlay is opt-in.

### Native development

You can also run the server directly with Python, without Docker, which gives you
instant edit/refresh and a real debugger:

```sh
python -m venv .venv
source .venv/Scripts/activate   # Windows Git Bash; use .venv\Scripts\Activate.ps1 on PowerShell
pip install -r requirements.txt
python scripts/sync_dev_assets.py   # one-time: extracts DejaVu fonts from the built image
python server/serve_dashboard.py
```

Notes:
- **Build the Docker image at least once first** (`docker compose build`), since
  `sync_dev_assets.py` extracts fonts from it. Icons are already vendored in
  `server/assets/icons/` and need no extraction.
- `GLANCES_URL` must be a real, LAN-reachable address when running natively.
  `host.docker.internal` (the Docker-only default) will not resolve.
- On startup the server prints a config banner (`glances=... tz=... icons=... font=...`).
  If icons or the DejaVu font weren't found, it says so there. Check that line first if
  the dashboard looks wrong.
- In Git Bash, use forward slashes: `python server/serve_dashboard.py`, not
  `python server\serve_dashboard.py` (backslashes are swallowed as escapes).

### Glances API calls

The dashboard uses the [Glances RESTful/JSON API v4](https://glances.readthedocs.io/en/latest/api/restful.html). It requests these read-only endpoints concurrently when rendering a fresh frame:

| Endpoint | Dashboard data |
| --- | --- |
| `/api/4/quicklook` | CPU, memory, swap, and system load percentages |
| `/api/4/system` | Host and operating-system description |
| `/api/4/uptime` | System uptime |
| `/api/4/mem` | Detailed used, total, and percentage memory values |
| `/api/4/sensors` | CPU/package temperature, when exposed by the host |
| `/api/4/fs` | Capacity and usage for the configured mount points |
| `/api/4/containers` | Container names and running states |

Glances also serves interactive API documentation from its own `/docs#/` route, normally `http://<glances-host>:61208/docs#/`. Start Glances in web-server mode with `glances -w`; its default API root is `http://localhost:61208/api/4`. Review the official documentation's security guidance before making the API reachable outside a trusted LAN.

## Configuration

Docker Compose reads `.env` from the project root; the native server reads it too
(via `server/dotenv_loader.py`), so the same file drives both workflows.

| Variable | Default | Purpose |
| --- | --- | --- |
| `DASHBOARD_TITLE` | `HOMELAB` | Heading displayed on the dashboard |
| `GLANCES_URL` | `http://host.docker.internal:61208/api/4` | Existing Glances API v4 base URL. Set this to a real LAN address for native runs. |
| `DISPLAY_TZ` | `UTC` | IANA timezone used for the displayed date and time |
| `LISTEN_ADDRESS` | `0.0.0.0` | Host interface `serve_dashboard.py` binds to natively, or that Compose publishes on |
| `PORT` | `8070` | Host port `serve_dashboard.py` binds to natively, or that Compose publishes on (the container always listens on `8070` internally) |
| `ICON_DIR` | `server/assets/icons` (relative to the server code) | Advanced: override where icon PNGs are read from |
| `FONT_DIR` | `server/assets/fonts` (relative to the server code) | Advanced: override where DejaVu `.ttf` files are read from |
| `OUTPUT_DIR` | `server/output` | Advanced: where `generate_demo.py` and the CLI write rendered PNGs (unused by the running server, which serves from memory) |
| `SYSTEM_DISK_LABEL` | `SYSTEM` | First disk label |
| `SYSTEM_DISK_MOUNT` | `/` | Exact Glances mount point for the first disk |
| `MEDIA_DISK_LABEL` | `MEDIA` | Second disk label |
| `MEDIA_DISK_MOUNT` | `/mnt/media` | Exact Glances mount point for the second disk |
| `WEATHER_ENABLED` | `false` | Enables Open-Meteo requests |
| `WEATHER_LOCATION` | `YOUR LOCATION` | Location label shown on screen |
| `WEATHER_LAT`, `WEATHER_LON` | `0`, `0` | Forecast coordinates |
| `WEATHER_TEMP_UNIT` | `fahrenheit` | Open-Meteo `fahrenheit` or `celsius` unit |
| `WEATHER_WIND_UNIT` | `mph` | Open-Meteo `mph`, `kmh`, `ms`, or `kn` unit |
| `WEATHER_CACHE_SECONDS` | `600` | Successful forecast cache duration |
| `WEATHER_RETRY_SECONDS` | `60` | Minimum delay after a failed forecast attempt |
| `RENDER_CACHE_SECONDS` | `2` | Short image cache that collapses duplicate requests |
| `RENDER_CONCURRENCY` | `2` | Maximum simultaneous image renders |
| `DEBUG` | `false` | Enables diagnostic server logging |

Weather is disabled by default. To enable it:

```dotenv
WEATHER_ENABLED=true
WEATHER_LOCATION=Example City
WEATHER_LAT=45.0000
WEATHER_LON=-123.0000
WEATHER_TEMP_UNIT=fahrenheit
WEATHER_WIND_UNIT=mph
```

Weather data is provided by [Open-Meteo](https://open-meteo.com/) under its published attribution terms.

## Image and preview endpoints

| Endpoint | Output |
| --- | --- |
| `/preview` | Auto-refreshing portrait browser preview |
| `/preview/landscape` | Auto-refreshing landscape browser preview |
| `/dash.png` | 758×1024 portrait PNG |
| `/dash-landscape.png` | 1024×758 landscape PNG for browser preview |
| `/dash-landscape-kindle.png` | Landscape dashboard rotated into a 758×1024 PW2 framebuffer |
| `/time` | Unix time used by the Kindle refresh scheduler |
| `/healthz` | Lightweight container health endpoint |

The HTTP service has no authentication. Bind it to a trusted LAN and do not expose it directly to the public internet. Set `LISTEN_ADDRESS=127.0.0.1` if only the local host should reach it.

## Install the KUAL extension

1. Copy `kindle-extension` to the Kindle USB drive as `extensions/kindle-dashboard`.
2. In that copied folder, duplicate `config.sh.example` as `config.sh`.
3. Set `DASHBOARD_BASE_URL` to an address the Kindle can reach:

   ```sh
   DASHBOARD_BASE_URL="http://192.0.2.10:8070"
   FULL_REFRESH_EVERY=5
   ```

4. Safely eject the Kindle. Open KUAL, choose **Homelab Dashboard**, and select portrait or landscape.

Do not include an endpoint path in `DASHBOARD_BASE_URL`. The extension selects the correct endpoint for each KUAL action. In landscape mode, hold the Kindle with its power button on the right.

The start script downloads a complete frame before stopping the native interface. If the dashboard server cannot be reached, the Kindle interface remains active. Once running, updates are scheduled just after each server-side minute changes; this avoids having to launch the dashboard on the zeroth second manually. Every fifth update is a full e-ink refresh by default to reduce ghosting.

## Exit behavior

Press the power button once and wait. The dashboard notices the hardware event quickly, but restarting the Kindle framework and repainting Home commonly takes tens of seconds on the Paperwhite 2. Repeated presses can trigger additional power behavior while restoration is underway.

Connecting USB storage also requests an exit. The extension displays a restoration message, waits for the application manager to become usable, opens Home, and repeats the Home request once for a reliable repaint. A forced reboot should be reserved for recovery if the normal exit does not complete.

Runtime logs are written to `extensions/kindle-dashboard/dashboard.log` and automatically trimmed.

## Battery and always-on use

The dashboard stops the normal Kindle framework while active and updates only once per minute, so display activity is modest. Wi-Fi, rendering downloads, and periodic full refreshes still consume power.

Keeping a lithium-ion battery continuously at full charge and high temperature can accelerate aging. Use a reputable low-power USB supply, keep the Kindle ventilated and out of direct sun, and periodically inspect it for unusual heat, swelling, or enclosure separation. Disconnect it if the battery appears damaged. The extension does not modify charging limits or battery firmware.

## Troubleshooting

- **Dashboard unavailable at start:** confirm the Kindle can open the server IP over Wi-Fi and that the host firewall allows the configured port.
- **Metrics unavailable:** call Glances `/api/4/quicklook` from another machine and confirm `GLANCES_URL` contains `/api/4`.
- **Containers missing:** give Glances read-only access to `/var/run/docker.sock` and verify `/api/4/containers`.
- **Disk missing:** inspect `/api/4/fs` and copy the exact `mnt_point` into the corresponding `.env` value.
- **Weather unavailable:** enable weather, use decimal latitude/longitude values, and confirm the container can reach `api.open-meteo.com`.
- **KUAL entry does not appear:** confirm the folder is exactly `extensions/kindle-dashboard` and contains `config.xml`, `menu.json`, `config.sh`, and `bin/`.
- **White screen after exit:** wait for framework restoration. The tested PW2 may take 30–60 seconds before Home is responsive.
- **Landscape is sideways:** use `/dash-landscape-kindle.png` through the supplied KUAL action, not the browser-oriented landscape PNG.
- **Icons missing or text looks wrong (no bold, wrong spacing):** check the startup banner
  the server prints. It reports how many icons were found and which font source was used.
  Icons are vendored in the repo, so a missing count usually means `ICON_DIR` was overridden
  incorrectly. A missing font usually means you're running natively and haven't run
  `python scripts/sync_dev_assets.py` yet (see [Native development](#native-development)).

## Development and tests

Dependencies are pinned in `requirements.txt`. Run the suite either the same way CI does
(natively), or through the Docker image production uses:

```sh
# Native
cd server && python -m unittest -v test_dashboard

# Docker
docker compose build
docker compose run --rm --no-deps dashboard python -m unittest -v test_dashboard.py
```

The test suite covers Glances failures, weather caching and mappings, metric formatting, both layouts, Kindle framebuffer rotation, all HTTP image routes, and that icons/fonts actually resolve (rather than silently falling back).

## Credits and licenses

Created by **ZEUSGMJ**.

[jackwuwei/kindle-dashboard](https://github.com/jackwuwei/kindle-dashboard) was used as a reference and architectural inspiration for serving a Pillow-rendered dashboard to a jailbroken Kindle. This project’s implementation is independently written.

Dashboard code is released under the [MIT License](LICENSE). Lucide icons are distributed with their original license and version information in `server/assets/icons/` (rasterized PNGs, used at runtime) and `server/assets/lucide/` (original SVG sources, kept for re-rasterizing if icons change).
