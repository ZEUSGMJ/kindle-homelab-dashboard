# Kindle Homelab Dashboard

A high-contrast homelab status dashboard rendered as grayscale PNGs for a jailbroken Kindle. The server reads an existing Glances REST API, optionally adds Open-Meteo weather, and serves portrait and landscape layouts. A KUAL extension fetches the appropriate image, keeps minute updates aligned with the server, and restores the Kindle interface when the power button is pressed.

![Landscape dashboard](images/dashboard-landscape.png)

## What you need

- Docker Engine with Docker Compose
- A reachable [Glances](https://nicolargo.github.io/glances/) web server using API v4
- For the display: a jailbroken Kindle with KUAL and Wi-Fi access to the dashboard server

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

Start the dashboard:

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

Docker Compose reads `.env` from the project root.

| Variable | Default | Purpose |
| --- | --- | --- |
| `DASHBOARD_TITLE` | `HOMELAB` | Heading displayed on the dashboard |
| `GLANCES_URL` | `http://host.docker.internal:61208/api/4` | Existing Glances API v4 base URL |
| `DISPLAY_TZ` | `UTC` | IANA timezone used for the displayed date and time |
| `LISTEN_ADDRESS` | `0.0.0.0` | Host interface published by Compose |
| `PORT` | `8070` | Host port published by Compose |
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
   DASHBOARD_BASE_URL="http://192.0.2.30:8070"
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

## Development and tests

Dependencies are pinned in `requirements.txt`. The supported test path uses the same Docker image as production:

```sh
docker compose build
docker compose run --rm --no-deps dashboard python -m unittest -v test_dashboard.py
```

The test suite covers Glances failures, weather caching and mappings, metric formatting, both layouts, Kindle framebuffer rotation, and all HTTP image routes.

## Credits and licenses

Created by **ZEUSGMJ**.

[jackwuwei/kindle-dashboard](https://github.com/jackwuwei/kindle-dashboard) was used as a reference and architectural inspiration for serving a Pillow-rendered dashboard to a jailbroken Kindle. This project’s implementation is independently written.

Dashboard code is released under the [MIT License](LICENSE). Lucide icons are distributed with their original license and version information in `server/assets/lucide/`.
