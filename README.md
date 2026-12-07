# Kindle Homelab Dashboard

A homelab monitoring dashboard designed for jailbroken Kindle devices. The server collects system metrics from an existing Glances API, optionally includes weather data from Open-Meteo, and renders grayscale dashboard images in portrait and landscape orientations.

A KUAL extension displays the dashboard, refreshes it every minute, and restores the Kindle interface when the power button is pressed.

![Landscape dashboard](images/dashboard-landscape.png)

## Requirements

- A running [Glances](https://nicolargo.github.io/glances/) web server with API v5 or v4
- A jailbroken Kindle with KUAL installed and network access to the dashboard server
- Docker Engine with Docker Compose (recommended), or Python 3.12+ for running the server directly

### Device compatibility

The dashboard has been tested on the Kindle Paperwhite 2 (6th generation, 758 × 1024).

Other Kindles with KUAL support may work, but framebuffer orientation, power button events, and firmware services may differ between devices.

The power button monitor expects the 16-byte `input_event` structure used by 32-bit ARM firmware. On devices with 64-bit firmware, this structure is 24 bytes, preventing the monitor from detecting power button events correctly.

This project does not jailbreak your Kindle. Refer to the [Kindle Modding Wiki](https://kindlemodding.org/) for device-specific instructions.

## Getting started

Setup has two parts: a server that creates the dashboard images, and an extension that displays them on the Kindle. Set up the server first, then follow [Kindle installation](#kindle-installation).

To run the server without downloading the repository, use the [published image](#using-the-published-image). Otherwise, clone or download the repository and create a local configuration file:

```sh
cp .env.example .env
```

On PowerShell:

```powershell
Copy-Item .env.example .env
```

Set `GLANCES_URL` in `.env` to your Glances API address. Include the API version in the URL (`/api/5` or `/api/4`).

```dotenv
GLANCES_URL=http://192.0.2.20:61208/api/5
DISPLAY_TZ=America/Los_Angeles
```

### Running with Docker

Build and start the dashboard server:

```sh
docker compose up -d --build
```

Open either of the following URLs in a browser:

- Portrait: http://localhost:8070/preview
- Landscape: http://localhost:8070/preview/landscape

The server can start without an active connection to Glances. Unavailable metrics are displayed as placeholders until data becomes available.

If metrics are missing, verify that the Glances API is accessible:

```sh
curl http://192.0.2.20:61208/api/5/quicklook
curl http://192.0.2.20:61208/api/5/containers
```

#### Using the published image

Each update to `main` that passes the tests is published as a `linux/amd64` image. To use it, add this service to your Compose file:

```yaml
services:
  kindle-dashboard:
    image: ghcr.io/zeusgmj/kindle-homelab-dashboard:latest
    restart: unless-stopped
    ports:
      - "8070:8070"
    environment:
      GLANCES_URL: http://192.0.2.20:61208/api/5
      DISPLAY_TZ: America/Los_Angeles
```

Add any other [server settings](#configuration) under `environment`. To update to the latest version:

```sh
docker compose pull && docker compose up -d
```

Images are also tagged with the full commit hash. Use one in place of `latest` to stay on a specific version or return to an earlier one.

The image contains only the server. The Kindle extension is [installed](#kindle-installation) and [updated](#updating-the-extension) separately.

#### Container monitoring

Glances requires access to the Docker socket to collect container information.

Stopped containers are excluded by default. To include them, add the following to `glances.conf`:

```ini
[containers]
all=True
```

The dashboard lists stopped containers first. If the container list exceeds the available display space, it scrolls every minute while keeping stopped containers visible.

#### Filesystem monitoring

Filesystem metrics depend on the host paths accessible to Glances.

Use the `/api/5/fs` endpoint to identify the available mount points and set the corresponding values in `.env` to match the returned `mnt_point` values.

## Configuration

Both Docker Compose and the standalone Python server read configuration from the `.env` file in the project root.

### Server settings

| Variable | Default | Description |
| --- | --- | --- |
| `DASHBOARD_TITLE` | `HOMELAB` | Dashboard heading |
| `GLANCES_URL` | `http://host.docker.internal:61208/api/5` | Glances API base URL, including the API version |
| `DISPLAY_TZ` | `UTC` | IANA time zone for the displayed date and time |
| `LISTEN_ADDRESS` | `0.0.0.0` | Network interface on which the server is exposed |
| `PORT` | `8070` | Server port exposed on the host |
| `RENDER_CACHE_SECONDS` | `2` | Duration for which rendered images are cached |
| `RENDER_CONCURRENCY` | `2` | Maximum number of concurrent image renders |
| `DEBUG` | `false` | Enables diagnostic logging |

When running without Docker, set `GLANCES_URL` to a reachable network address. The `host.docker.internal` hostname is intended for Docker environments.

The Docker container listens on port `8070` internally, regardless of the configured host port.

### Storage settings

| Variable | Default | Description |
| --- | --- | --- |
| `SYSTEM_DISK_LABEL` | `SYSTEM` | Display label for the first disk |
| `SYSTEM_DISK_MOUNT` | `/` | Glances mount point for the first disk |
| `MEDIA_DISK_LABEL` | `MEDIA` | Display label for the second disk |
| `MEDIA_DISK_MOUNT` | `/mnt/media` | Glances mount point for the second disk |

Mount points must match the values returned by the Glances filesystem endpoint.

### Weather settings

Weather integration is disabled by default.

| Variable | Default | Description |
| --- | --- | --- |
| `WEATHER_ENABLED` | `false` | Enables weather integration |
| `WEATHER_LOCATION` | `YOUR LOCATION` | Location name displayed on the dashboard |
| `WEATHER_LAT` | `0` | Latitude in decimal degrees |
| `WEATHER_LON` | `0` | Longitude in decimal degrees |
| `WEATHER_TEMP_UNIT` | `fahrenheit` | Temperature unit: `fahrenheit` or `celsius` |
| `WEATHER_WIND_UNIT` | `mph` | Wind speed unit: `mph`, `kmh`, `ms`, or `kn` |
| `WEATHER_CACHE_SECONDS` | `600` | Duration for which successful weather responses are cached |
| `WEATHER_RETRY_SECONDS` | `60` | Minimum interval between failed weather requests |

To enable weather integration, update `.env` with your location and preferred units:

```dotenv
WEATHER_ENABLED=true
WEATHER_LOCATION=Example City
WEATHER_LAT=45.0000
WEATHER_LON=-123.0000
WEATHER_TEMP_UNIT=fahrenheit
WEATHER_WIND_UNIT=mph
```

Weather data is provided by [Open-Meteo](https://open-meteo.com/) under its published attribution terms.

### Asset and output settings

These settings are primarily intended for development and customization.

| Variable | Default | Description |
| --- | --- | --- |
| `ICON_DIR` | `server/assets/icons` | Directory containing rasterized icons |
| `FONT_DIR` | `server/assets/fonts` | Directory containing DejaVu fonts |
| `OUTPUT_DIR` | `server/output` | Output directory for images generated using the CLI or demo script |

The default asset directories are resolved relative to the server code.

`OUTPUT_DIR` does not affect the running HTTP server, which serves rendered images directly from memory.

## Kindle installation

1. Download [`kindle-dashboard.zip`](https://github.com/ZEUSGMJ/kindle-homelab-dashboard/releases/latest/download/kindle-dashboard.zip) from the latest release and extract it on your computer.
2. Connect the Kindle to your computer over USB.
3. Copy the extracted `kindle-dashboard` folder that contains `config.xml` into the Kindle's `extensions` folder.
4. On the Kindle, open `extensions/kindle-dashboard` and make a copy of `config.sh.example` named `config.sh`.
5. Update `DASHBOARD_BASE_URL` in `config.sh` with the address of your dashboard server.

   ```sh
   DASHBOARD_BASE_URL="http://192.0.2.10:8070"
   FULL_REFRESH_EVERY=5
   ```

6. Safely eject the Kindle.
7. Open KUAL, select **Homelab Dashboard**, and choose portrait or landscape mode.

Use the server's base URL without an endpoint path. The extension selects the appropriate endpoint based on the selected orientation.

In landscape mode, position the Kindle with the power button on the right.

### Updating the extension

1. [Exit the dashboard](#exiting-the-dashboard) and connect the Kindle to your computer over USB.
2. Download and extract the latest [`kindle-dashboard.zip`](https://github.com/ZEUSGMJ/kindle-homelab-dashboard/releases/latest/download/kindle-dashboard.zip).
3. Copy the contents of the extracted `kindle-dashboard` folder into `extensions/kindle-dashboard` on the Kindle and replace the existing files. The ZIP does not include `config.sh`, so your settings are kept.
4. Safely eject the Kindle and start the dashboard from KUAL.

### Refresh behavior

The extension downloads an initial dashboard image before stopping the Kindle interface. If the server is unreachable, the Kindle interface remains active.

Once the dashboard is running, updates occur shortly after each minute boundary, synchronized with the server clock.

A full e-ink refresh is performed every fifth update by default to reduce ghosting. This interval can be adjusted using `FULL_REFRESH_EVERY` in `config.sh`.

If two updates in a row fail, the Kindle keeps the last dashboard image and shows an offline indicator over it. These settings in `config.sh` control it:

| Setting | Default | Purpose |
| --- | --- | --- |
| `OFFLINE_AFTER_FAILURES` | `2` | Failed updates in a row before the indicator appears |
| `OFFLINE_STRIP_EVERY` | `5` | How often to download a new indicator image, in successful updates. Set it to `0` to show a plain text message instead |

### Exiting the dashboard

Press the power button once to exit the dashboard and restore the Kindle interface.

Restoring the Kindle framework and repainting the Home screen may take several seconds on the Paperwhite 2. Avoid pressing the power button repeatedly while restoration is in progress.

Connecting the Kindle over USB for storage access also exits the dashboard.

During restoration, the extension displays a status message, waits for the application manager to become available, and requests the Home screen twice to ensure the display is repainted.

If the normal exit process fails, a forced reboot may be necessary.

Runtime logs are stored in `extensions/kindle-dashboard/dashboard.log` and automatically trimmed to limit file growth.

## API endpoints

### Dashboard server

| Endpoint | Description |
| --- | --- |
| `/preview` | Auto-refreshing portrait browser preview |
| `/preview/landscape` | Auto-refreshing landscape browser preview |
| `/dash.png` | Portrait dashboard image (758 × 1024) |
| `/dash-landscape.png` | Landscape dashboard image (1024 × 758) |
| `/dash-landscape-kindle.png` | Landscape image rotated for the Paperwhite 2 framebuffer (758 × 1024) |
| `/time` | Unix timestamp used to synchronize Kindle updates |
| `/healthz` | Server health check |

The dashboard server does not provide authentication. Keep it accessible only within a trusted network and avoid exposing it directly to the public internet.

To restrict access to the host machine, set:

```dotenv
LISTEN_ADDRESS=127.0.0.1
```

### Glances API

The dashboard uses the [Glances RESTful API](https://glances.readthedocs.io/en/latest/api/restful.html) to collect system metrics.

Both API v5 and v4 are supported. The API version specified in `GLANCES_URL` determines which endpoints the server uses.

The following read-only endpoints are requested concurrently when generating a new dashboard image:

| Endpoint | Data |
| --- | --- |
| `/api/5/quicklook` | CPU, memory, swap, and system load percentages |
| `/api/5/system` | Host and operating system information |
| `/api/5/uptime` | System uptime |
| `/api/5/mem` | Memory usage and capacity |
| `/api/5/sensors` | CPU and package temperatures, when available |
| `/api/5/fs` | Storage usage and capacity |
| `/api/5/containers` | Container names and running states |

For Glances API v4, replace `/api/5` with `/api/4`.

Interactive API documentation is available at:

```text
http://<glances-host>:61208/docs#/
```

#### Network access

Start Glances in web server mode:

```sh
glances -w
```

Glances 5 listens on `127.0.0.1` by default. To allow access from another machine or container, configure it to listen on all network interfaces:

```sh
glances -w -B 0.0.0.0
```

If Glances runs in Docker, add `-B 0.0.0.0` to the `GLANCES_OPT` environment variable.

The Glances API does not require a password by default. Refer to the official Glances security documentation before allowing access outside a trusted network.

## Development

### Docker development

The standard Docker Compose configuration copies the server source into the image. Changes to the source therefore require rebuilding the image.

The development Compose configuration mounts the local `server/` directory into the container, allowing source changes to take effect after restarting the service.

Start the development environment:

```sh
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d
```

After modifying the source, restart the service:

```sh
docker compose -f docker-compose.yml -f docker-compose.dev.yml restart
```

The development configuration also enables debug logging and relaxes the read-only filesystem restrictions used by the standard configuration.

To run the standard configuration, omit the development Compose file:

```sh
docker compose up -d --build
```

### Local development

The server can also run directly with Python without using a Docker container at runtime.

Build the Docker image once before setting up the local environment. The asset synchronization script uses the image to extract the required DejaVu fonts.

```sh
docker compose build
```

Create a Python virtual environment:

```sh
python -m venv .venv
```

Activate the virtual environment using the command appropriate for your shell.

**Linux or macOS**

```sh
source .venv/bin/activate
```

**Windows (Git Bash)**

```sh
source .venv/Scripts/activate
```

**Windows (PowerShell)**

```powershell
.venv\Scripts\Activate.ps1
```

Install dependencies and synchronize the required assets:

```sh
pip install -r requirements.txt
python scripts/sync_dev_assets.py
```

Start the server:

```sh
python server/serve_dashboard.py
```

The icon assets are included in the repository under `server/assets/icons/` and do not require extraction.

Ensure `GLANCES_URL` in `.env` points to a reachable network address rather than `host.docker.internal`.

On startup, the server logs the configured Glances address, time zone, icon availability, and font source. Check this output if the dashboard displays missing icons or unexpected typography.

When using Git Bash, use forward slashes in file paths.

### Running tests

Python dependencies are pinned in `requirements.txt`.

Tests can run locally or within the Docker environment.

**Local**

```sh
cd server
python -m unittest -v test_dashboard
```

**Docker**

```sh
docker compose build
docker compose run --rm --no-deps dashboard python -m unittest -v test_dashboard.py
```

The test suite covers:

- Glances API failures and unavailable metrics
- Weather caching and condition mapping
- Metric formatting
- Portrait and landscape layouts
- Kindle framebuffer rotation
- HTTP image endpoints
- Icon and font availability

### Releasing the Kindle extension

Publish a GitHub release from `main` when files in `kindle-extension/` change. The release workflow builds `kindle-dashboard.zip` and attaches it to the release.

The server image does not need a release. It is published after each update to `main`.

## Battery and continuous operation

The extension stops the Kindle framework while the dashboard is active and updates the display once per minute.

Although e-ink displays require relatively little power between updates, Wi-Fi connectivity, image downloads, and periodic full refreshes continue to consume power.

Keeping a lithium-ion battery fully charged for extended periods, particularly at elevated temperatures, can accelerate battery degradation.

For continuous operation:

- Use a reliable USB power supply.
- Keep the Kindle ventilated and away from direct sunlight.
- Periodically inspect the device for unusual heat, battery swelling, or enclosure separation.
- Disconnect the device from power if the battery shows signs of damage.

The extension does not modify charging limits or battery firmware.

## Troubleshooting

### Dashboard does not start

Verify that the Kindle can reach the dashboard server over Wi-Fi. Check the configured server address and ensure the host firewall allows connections to the dashboard port.

### System metrics are unavailable

Verify that the Glances API is reachable from another machine.

```sh
curl http://192.0.2.20:61208/api/5/quicklook
```

Ensure `GLANCES_URL` includes the correct API version. If connections to Glances 5 are refused, verify that it was started with the appropriate bind address.

### Containers are missing

Ensure Glances has read-only access to `/var/run/docker.sock` and verify that the `/api/5/containers` endpoint returns container information.

If stopped containers are missing, enable `all=True` under `[containers]` in `glances.conf`.

### Storage metrics are missing

Inspect the response from `/api/5/fs` and update the corresponding mount point in `.env` to match the returned `mnt_point` value.

### Weather data is unavailable

Ensure weather integration is enabled and that valid decimal coordinates are configured.

Verify that the server can reach `api.open-meteo.com`.

### KUAL does not display the extension

Verify that the extension is installed at `extensions/kindle-dashboard` and contains the following files and directories:

```text
extensions/kindle-dashboard/
├── bin/
├── config.xml
├── config.sh
└── menu.json
```

### White screen after exiting

Allow the Kindle framework to finish restoring. On the Paperwhite 2, the Home screen may take 30–60 seconds to become responsive.

Avoid pressing the power button repeatedly during this process.

### Incorrect landscape orientation

Use the landscape action provided by the KUAL extension.

The Kindle requires `/dash-landscape-kindle.png`, which is rotated for its framebuffer. The standard `/dash-landscape.png` endpoint is intended for browser previews.

### Missing icons or incorrect typography

Check the server's startup logs for icon availability and the configured font source.

Icons are included in the repository. If they are missing, verify that `ICON_DIR` points to the correct directory.

When running locally, missing fonts may indicate that the asset synchronization script has not been run:

```sh
python scripts/sync_dev_assets.py
```

Refer to [Local development](#local-development) for the complete setup instructions.

## Credits and licenses

Created by **ZEUSGMJ**.

[jackwuwei/kindle-dashboard](https://github.com/jackwuwei/kindle-dashboard) served as an architectural reference for displaying Pillow-rendered dashboard images on a jailbroken Kindle. This project's implementation was developed independently.

The dashboard is released under the [MIT License](LICENSE).

[Lucide](https://lucide.dev/) icons are distributed with their original license and version information:

- `server/assets/icons/` — Rasterized PNG icons used by the dashboard.
- `server/assets/lucide/` — Original SVG sources retained for generating updated icon assets.
