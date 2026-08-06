# Generate privacy-safe dashboard screenshots from fictional data for documentation.

import os
from datetime import datetime
from zoneinfo import ZoneInfo

from render_dashboard import render, render_landscape


def fixture():
    gib = 1024 ** 3
    containers = [
        {"name": f"service-{index:02d}", "status": "exited" if index == 7 else "running"}
        for index in range(27)
    ]
    stats = {
        "hostname": "Demo Linux host",
        "cpu": 6,
        "mem": 28,
        "mem_used": 4.3 * gib,
        "mem_total": 15.5 * gib,
        "temperature": 56,
        "temperature_unit": "C",
        "swap": 12,
        "load": 1.4,
        "uptime": "10 days, 6:13:34",
        "disks": [
            {"mnt_point": "/", "percent": 25, "used": 128 * gib, "size": 512 * gib},
            {"mnt_point": "/mnt/media", "percent": 50, "used": 1_000 * gib, "size": 2_000 * gib},
        ],
        "containers": containers,
        "error": None,
    }
    weather = {
        "location": "Example City",
        "temperature": 72,
        "apparent_temperature": 70,
        "weather_code": 0,
        "condition": "Clear",
        "is_day": True,
        "wind_speed": 5,
        "high": 78,
        "low": 55,
        "precip_probability": 0,
        "stale": False,
        "error": None,
    }
    now = datetime(2026, 1, 15, 18, 49, 33, tzinfo=ZoneInfo("UTC"))
    return stats, weather, now


def main():
    output_dir = os.environ.get("OUTPUT_DIR", "/app/output")
    os.makedirs(output_dir, exist_ok=True)
    stats, weather, now = fixture()
    render(stats, now, weather).save(os.path.join(output_dir, "dashboard-portrait.png"))
    render_landscape(stats, now, weather).save(os.path.join(output_dir, "dashboard-landscape.png"))


if __name__ == "__main__":
    main()
