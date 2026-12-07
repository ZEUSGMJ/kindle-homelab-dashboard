import http.client
import io
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer
from unittest import mock
from zoneinfo import ZoneInfo

from PIL import Image

import render_dashboard as dashboard
import serve_dashboard as server


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


WEATHER_PAYLOAD = {
    "current": {
        "temperature_2m": 67.4,
        "apparent_temperature": 66.1,
        "weather_code": 2,
        "wind_speed_10m": 7.6,
        "is_day": 0,
    },
    "daily": {
        "temperature_2m_max": [75.2],
        "temperature_2m_min": [51.4],
        "precipitation_probability_max": [20],
    },
}


def reset_weather_cache():
    dashboard._weather_cache.clear()
    dashboard._weather_cache.update(
        {"data": None, "fetched_at": 0.0, "last_attempt": 0.0, "error": None}
    )


def render_fixture():
    containers = [
        {"name": f"service-{index:02d}", "status": "running" if index != 7 else "exited"}
        for index in range(27)
    ]
    gib = 1024 ** 3
    stats = {
        "hostname": "Demo Linux host",
        "cpu": 6.0,
        "mem": 27.0,
        "mem_used": 4.3 * gib,
        "mem_total": 15.5 * gib,
        "temperature": 56,
        "temperature_unit": "C",
        "swap": 12.0,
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


class WeatherTests(unittest.TestCase):
    def setUp(self):
        reset_weather_cache()
        patcher = mock.patch.object(dashboard, "WEATHER_ENABLED", True)
        patcher.start()
        self.addCleanup(patcher.stop)

    @mock.patch("render_dashboard.requests.get")
    def test_weather_is_parsed_and_cached(self, get):
        get.return_value = FakeResponse(WEATHER_PAYLOAD)
        with mock.patch("render_dashboard.time.monotonic", side_effect=[100.0, 101.0]):
            first = dashboard.collect_weather()
            second = dashboard.collect_weather()

        self.assertEqual(first["condition"], "Partly cloudy")
        self.assertEqual(first["high"], 75.2)
        self.assertFalse(first["is_day"])
        self.assertFalse(first["stale"])
        self.assertFalse(second["stale"])
        get.assert_called_once()

    @mock.patch("render_dashboard.requests.get", side_effect=RuntimeError("offline"))
    def test_failure_retains_last_good_weather(self, _get):
        self.addCleanup(reset_weather_cache)
        dashboard._weather_cache.update(
            {
                "data": {"location": "Example City", "temperature": 64, "weather_code": 0},
                "fetched_at": 100.0,
                "last_attempt": 0.0,
                "error": None,
            }
        )
        with mock.patch("render_dashboard.time.monotonic", return_value=1000.0):
            result = dashboard.collect_weather()

        self.assertTrue(result["stale"])
        self.assertEqual(result["temperature"], 64)
        self.assertIn("offline", result["error"])

    def test_disabled_weather_does_not_make_a_request(self):
        with mock.patch.object(dashboard, "WEATHER_ENABLED", False), mock.patch(
            "render_dashboard.requests.get"
        ) as get:
            result = dashboard.collect_weather()

        self.assertTrue(result["disabled"])
        get.assert_not_called()

    @mock.patch("render_dashboard.requests.get")
    def test_null_weather_fields_keep_the_payload(self, get):
        payload = {
            "current": {**WEATHER_PAYLOAD["current"], "weather_code": None, "is_day": None},
            "daily": WEATHER_PAYLOAD["daily"],
        }
        get.return_value = FakeResponse(payload)
        with mock.patch("render_dashboard.time.monotonic", return_value=100.0):
            result = dashboard.collect_weather()

        self.assertEqual(result["temperature"], 67.4)
        self.assertEqual(result["weather_code"], -1)
        self.assertEqual(result["condition"], "Unknown")
        self.assertTrue(result["is_day"])
        self.assertIsNone(result["error"])

    def test_weather_icon_mappings(self):
        self.assertEqual(dashboard.weather_icon_name(0, True), "sun")
        self.assertEqual(dashboard.weather_icon_name(0, False), "moon")
        self.assertEqual(dashboard.weather_icon_name(63), "cloud-rain")
        self.assertEqual(dashboard.weather_icon_name(75), "cloud-snow")
        self.assertEqual(dashboard.weather_icon_name(95), "cloud-lightning")


class StatsTests(unittest.TestCase):
    def setUp(self):
        # The module loads a developer's .env, which can point at other mounts.
        mounts = (("SYSTEM", "/"), ("MEDIA", "/mnt/media"))
        patcher = mock.patch.object(dashboard, "DISK_CONFIG", mounts)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_collects_metrics_and_sorts_containers(self):
        responses = {
            "/quicklook": {"cpu": 6, "mem": 27, "swap": 12, "load": 1.4},
            "/system": {"hr_name": "Demo Linux host"},
            "/uptime": "10 days, 6:13:34",
            "/mem": {"percent": 27.4, "used": 4 * 1024**3, "total": 16 * 1024**3},
            "/sensors": [
                {"label": "Core 0", "unit": "C", "value": 55},
                {"label": "Package id 0", "unit": "C", "value": 56},
            ],
            "/fs": [
                {"device_name": "/dev/a", "mnt_point": "/", "percent": 25},
                {"device_name": "/dev/b", "mnt_point": "/mnt/media", "percent": 50},
            ],
            "/containers": [
                {"name": "zeta", "status": "running"},
                {"name": "alpha", "status": "exited"},
            ],
        }
        with mock.patch("render_dashboard.glances_get", side_effect=lambda path: responses[path]):
            stats = dashboard.collect_stats()

        self.assertEqual(stats["mem"], 27.4)
        self.assertEqual(stats["temperature"], 56)
        self.assertEqual([item["name"] for item in stats["containers"]], ["alpha", "zeta"])
        self.assertEqual(
            [dashboard.disk_label(item["mnt_point"]) for item in stats["disks"]],
            ["SYSTEM", "MEDIA"],
        )

    def test_collects_metrics_from_api_v5(self):
        responses = {
            "/quicklook": {"cpu": 4.9, "mem": 39.6, "swap": 2.3, "load": 4.9, "_levels": {}},
            "/system": {"hr_name": "Demo Linux host", "_levels": {}},
            "/uptime": {"seconds": 73111, "_levels": {}},
            "/mem": {"percent": 40.1, "used": 6 * 1024**3, "total": 16 * 1024**3, "_levels": {}},
            "/sensors": {"data": [{"label": "Package id 0", "unit": "C", "value": 56}], "_levels": {}},
            "/fs": {
                "data": [
                    {"mnt_point": "/", "percent": 15.8},
                    {"mnt_point": "/mnt/media", "percent": 51.9},
                ],
                "_key": "mnt_point",
            },
            "/containers": {
                "data": [
                    {"name": "zeta", "status": "running"},
                    {"name": "alpha", "status": "healthy"},
                ],
                "_key": "name",
            },
        }
        with mock.patch("render_dashboard.glances_get", side_effect=lambda path: responses[path]):
            stats = dashboard.collect_stats()

        self.assertIsNone(stats["error"])
        self.assertEqual(stats["uptime"], "20:18:31")
        self.assertEqual(stats["temperature"], 56)
        self.assertEqual([item["percent"] for item in stats["disks"]], [15.8, 51.9])
        self.assertEqual([item["name"] for item in stats["containers"]], ["alpha", "zeta"])

    def test_uptime_matches_across_api_versions(self):
        self.assertEqual(dashboard.glances_uptime({"seconds": 886414}), "10 days, 6:13:34")
        self.assertEqual(dashboard.glances_uptime("10 days, 6:13:34"), "10 days, 6:13:34")
        self.assertIsNone(dashboard.glances_uptime({}))
        self.assertIsNone(dashboard.glances_uptime(None))

    def test_partial_glances_failure_keeps_available_metrics(self):
        def fetch(path):
            if path == "/quicklook":
                return {"cpu": 8, "mem": 20, "swap": 0, "load": 0.5}
            raise RuntimeError("unavailable")

        with mock.patch("render_dashboard.glances_get", side_effect=fetch):
            stats = dashboard.collect_stats()

        self.assertEqual(stats["cpu"], 8)
        self.assertIn("unavailable", stats["error"])
        self.assertEqual(dashboard.glances_notice(stats), "Some stats unavailable")

    def test_notice_when_every_glances_request_fails(self):
        with mock.patch("render_dashboard.glances_get", side_effect=RuntimeError("refused")):
            stats = dashboard.collect_stats()

        self.assertEqual(dashboard.glances_notice(stats), "Glances unavailable")
        self.assertIsNone(dashboard.glances_notice({"error": None}))

    def test_mounts_sharing_a_device_both_match(self):
        def fetch(path):
            if path == "/fs":
                return [
                    {"device_name": "/dev/sda2", "mnt_point": "/", "percent": 25},
                    {"device_name": "/dev/sda2", "mnt_point": "/mnt/media", "percent": 50},
                ]
            return {}

        with mock.patch("render_dashboard.glances_get", side_effect=fetch):
            stats = dashboard.collect_stats()

        self.assertEqual(
            [item["mnt_point"] for item in stats["disks"]],
            ["/", "/mnt/media"],
        )

    def test_formatters_use_consistent_units(self):
        gib = 1024 ** 3
        self.assertEqual(dashboard.format_memory(4.3 * gib, 15.5 * gib, 27.6), "4.3 / 15.5 GiB (28%)")
        self.assertEqual(
            dashboard.format_disk_capacity({"used": 1_296 * gib, "size": 1_968 * gib}),
            "672 GiB Free (1296/1968 GiB)",
        )
        self.assertEqual(dashboard.format_temperature(56, "C"), "56\N{DEGREE SIGN}C")


class ContainerPageTests(unittest.TestCase):
    def pages(self, total, minutes, down=()):
        containers = [
            {"name": str(index), "status": "exited" if index in down else "running"}
            for index in range(total)
        ]
        result = []
        for minute in range(minutes):
            now = datetime.fromtimestamp(minute * 60, ZoneInfo("UTC"))
            visible, label = dashboard.visible_containers(containers, 3, 9, now)
            result.append(([item["name"] for item in visible], label))
        return result

    def test_single_page_has_no_label_and_lists_stopped_first(self):
        for names, label in self.pages(27, 2, down={20}):
            self.assertIsNone(label)
            self.assertEqual(len(names), 27)
            self.assertEqual(names[:2], ["20", "0"])

    def test_overflow_scrolls_by_whole_rows_each_minute(self):
        pages = self.pages(32, 3)
        self.assertEqual([label for _, label in pages], ["Page 1 of 2", "Page 2 of 2", "Page 1 of 2"])
        self.assertEqual([names[0] for names, _ in pages], ["0", "6", "0"])

    def test_stopped_containers_stay_on_every_page(self):
        for names, _ in self.pages(70, 6, down={5, 60}):
            self.assertEqual(names[:2], ["5", "60"])

    def test_every_container_appears_in_one_cycle(self):
        for total in range(28, 100):
            for down_count in (0, 1, 4, 24, 25, total):
                down = set(range(min(down_count, total)))
                page_count = int(self.pages(total, 1, down)[0][1].split()[-1])
                pages = self.pages(total, page_count, down)
                self.assertTrue(all(len(names) <= 27 for names, _ in pages))
                self.assertEqual(len({name for names, _ in pages for name in names}), total)


class RenderTests(unittest.TestCase):
    def test_all_orientations_are_grayscale_and_correctly_sized(self):
        stats, weather, now = render_fixture()
        portrait = dashboard.render(stats, now, weather)
        landscape = dashboard.render_landscape(stats, now, weather)
        kindle = dashboard.render_landscape_for_kindle(stats, now, weather)

        self.assertEqual((portrait.size, portrait.mode), ((758, 1024), "L"))
        self.assertEqual((landscape.size, landscape.mode), ((1024, 758), "L"))
        self.assertEqual((kindle.size, kindle.mode), ((758, 1024), "L"))
        self.assertEqual(kindle, landscape.rotate(-90, expand=True))

    def test_battery_renders_at_every_level_in_all_layouts(self):
        stats, weather, now = render_fixture()
        for render in (dashboard.render, dashboard.render_landscape):
            without_battery = render(stats, now, weather).tobytes()
            frames = {
                render(stats, now, weather, level, charging).tobytes()
                for level in (0, 50, 100)
                for charging in (False, True)
            }
            self.assertEqual(len(frames), 6)
            self.assertNotIn(without_battery, frames)
        for orientation in ("portrait", "landscape-kindle"):
            dashboard.render_offline_strip(orientation, "14:09", 0, True)

    def test_render_survives_null_weather_code(self):
        stats, weather, now = render_fixture()
        weather["weather_code"] = None
        weather["is_day"] = None
        dashboard.render(stats, now, weather)
        dashboard.render_landscape(stats, now, weather)

    def test_preview_pages_reference_exact_image_routes(self):
        portrait = server.PREVIEW_HTML.decode()
        landscape = server.LANDSCAPE_PREVIEW_HTML.decode()
        self.assertIn("/dash.png?preview=", portrait)
        self.assertIn("758 x 1024", portrait)
        self.assertIn("/dash-landscape.png?preview=", landscape)
        self.assertIn("1024 x 758", landscape)

    def test_icons_are_vendored_and_resolve(self):
        self.assertGreater(dashboard.icon_count(), 0, f"no icons found in {dashboard.ICON_DIR}")
        self.assertIsNotNone(dashboard._icon_mask("cpu", 16), f"icon 'cpu' failed to load from {dashboard.ICON_DIR}")

    def test_dejavu_font_is_used_when_available(self):
        regular = dashboard.font(16)
        fallback = dashboard.ImageFont.load_default(size=16)
        if regular.getname() == fallback.getname():
            self.skipTest("DejaVu fonts not available on this machine (run scripts/sync_dev_assets.py)")

        bold = dashboard.font(16, bold=True)
        self.assertEqual(regular.getname()[0], "DejaVu Sans")
        self.assertNotEqual(regular.getname(), bold.getname())


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.DashboardHandler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.httpd.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)

    def fetch(self, path):
        with urllib.request.urlopen(self.base_url + path, timeout=2) as response:
            return response.status, response.headers, response.read()

    def test_metadata_routes(self):
        status, headers, body = self.fetch("/healthz")
        self.assertEqual((status, body), (200, b"ok\n"))
        self.assertTrue(headers["Content-Type"].startswith("text/plain"))

        status, _, body = self.fetch("/time")
        self.assertEqual(status, 200)
        self.assertTrue(body.strip().isdigit())

    def test_image_routes(self):
        stats, weather, now = render_fixture()
        images = {
            "portrait": dashboard.render(stats, now, weather),
            "landscape": dashboard.render_landscape(stats, now, weather),
            "landscape-kindle": dashboard.render_landscape_for_kindle(stats, now, weather),
        }

        def fake_render(orientation, battery=None, charging=False):
            output = io.BytesIO()
            images[orientation].save(output, "PNG")
            return output.getvalue(), now

        with mock.patch("serve_dashboard.render_for_request", side_effect=fake_render):
            for path, size in (
                ("/dash.png", (758, 1024)),
                ("/dash-landscape.png", (1024, 758)),
                ("/dash-landscape-kindle.png", (758, 1024)),
            ):
                status, headers, body = self.fetch(path)
                self.assertEqual(status, 200)
                self.assertEqual(headers["Content-Type"], "image/png")
                self.assertEqual(Image.open(io.BytesIO(body)).size, size)

    def test_head_image_route_does_not_render(self):
        with mock.patch("serve_dashboard.render_for_request") as render:
            request = urllib.request.Request(self.base_url + "/dash.png", method="HEAD")
            with urllib.request.urlopen(request, timeout=2) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers["Content-Type"], "image/png")
                self.assertEqual(response.read(), b"")
        render.assert_not_called()

    def test_client_disconnect_is_not_a_render_failure(self):
        rendered = (b"png", datetime.now(ZoneInfo("UTC")))
        with (
            mock.patch("serve_dashboard.render_for_request", return_value=rendered),
            mock.patch("serve_dashboard.render_offline_strip_png", return_value=b"png"),
            mock.patch.object(self.httpd, "handle_error") as handle_error,
        ):
            for path in ("/dash.png", "/offline-strip.png"):
                with mock.patch.object(
                    server.DashboardHandler, "_send_bytes", side_effect=ConnectionAbortedError
                ) as send:
                    with self.assertRaises(http.client.RemoteDisconnected):
                        self.fetch(path)
                send.assert_called_once()
        handle_error.assert_not_called()

    def test_render_failure_returns_503(self):
        with mock.patch("serve_dashboard.render_for_request", side_effect=RuntimeError("broken")):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.fetch("/dash.png")
        self.assertEqual(error.exception.code, 503)

    def test_unknown_route_is_404(self):
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.fetch("/missing")
        self.assertEqual(error.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
