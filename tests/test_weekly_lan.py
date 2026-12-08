"""The LAN screen can only publish a complete confirmed data snapshot."""
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import yaml

from pipeline import weekly_lan
from tests.test_weekly_standalone import fixture


REPO = Path(__file__).resolve().parents[1]


class WeeklyLanTests(unittest.TestCase):
    def test_publication_preserves_the_design_and_includes_allowlisted_object_details(self):
        with TemporaryDirectory() as folder:
            target = Path(folder) / "index.html"
            data = fixture()
            data["load_monitoring_2_0"]["rv"]["internal_note"] = "never-export-this"
            with patch.object(weekly_lan, "confirmed_release", return_value=Path(folder) / "confirmed"), patch.object(weekly_lan, "DataAccess") as access:
                access.return_value.load_monitoring_2_0.return_value = data["load_monitoring_2_0"]
                access.return_value.load_vvod_static.return_value = data["load_vvod_static"]
                metadata = weekly_lan.publish(folder, target, "2026-12-07")
            html = target.read_text(encoding="utf-8")
            self.assertIn('body class="tv"', html)
            self.assertIn("Ввод недвижимости по неделям", html)
            self.assertIn('src="/refresh.js"', html)
            self.assertIn("connect-src 'self'", html)
            self.assertNotIn("__SCREEN_PUBLICATION__", html)
            self.assertNotIn("__WEEKLY_INPUT_DATA__", html)
            self.assertIn("private-object-address", html)
            self.assertNotIn("never-export-this", html)
            embedded = json.loads(re.search(r'id="screen-publication">(.*?)</script>', html).group(1))
            self.assertEqual(embedded, metadata)
            self.assertEqual(metadata["day"], "2026-12-07")
            self.assertEqual(metadata["sourceDate"], "2026-11-25")
            self.assertEqual(metadata["release"], "confirmed")
            if os.name != "nt":
                self.assertEqual(target.stat().st_mode & 0o777, 0o644)

    def test_build_or_atomic_replace_failure_preserves_the_old_page(self):
        with TemporaryDirectory() as folder:
            target = Path(folder) / "index.html"
            target.write_text("previous-page", encoding="utf-8")
            with patch.object(weekly_lan, "confirmed_release", return_value=Path(folder) / "confirmed"), patch.object(weekly_lan, "DataAccess") as access:
                access.return_value.load_monitoring_2_0.side_effect = RuntimeError("Invalid monitoring")
                with self.assertRaises(RuntimeError):
                    weekly_lan.publish(folder, target, "2026-12-07")
                self.assertEqual(target.read_text(), "previous-page")
                access.return_value.load_monitoring_2_0.side_effect = None
                access.return_value.load_monitoring_2_0.return_value = fixture()["load_monitoring_2_0"]
                access.return_value.load_vvod_static.return_value = {}
                with patch.object(weekly_lan.os, "replace", side_effect=OSError("No space")), self.assertRaises(OSError):
                    weekly_lan.publish(folder, target, "2026-12-07")
            self.assertEqual(target.read_text(), "previous-page")
            self.assertEqual(list(Path(folder).glob(".weekly-*.tmp")), [])

    def test_pending_or_unpublished_data_is_never_used(self):
        with TemporaryDirectory() as folder:
            runtime = Path(folder)
            with self.assertRaisesRegex(RuntimeError, "symlink"):
                weekly_lan.confirmed_release(runtime)
            (runtime / "pending.json").write_text("{}")
            with self.assertRaisesRegex(RuntimeError, "pending"):
                weekly_lan.confirmed_release(runtime)

    def test_live_must_pin_a_release_inside_the_runtime(self):
        with TemporaryDirectory() as folder:
            runtime = Path(folder) / "runtime"
            release = runtime / "releases/confirmed"
            release.mkdir(parents=True)
            try:
                (runtime / "live").symlink_to("releases/confirmed", target_is_directory=True)
            except OSError as exc:
                self.skipTest(f"Symlinks not available: {exc}")
            self.assertEqual(weekly_lan.confirmed_release(runtime), release.resolve())
            (runtime / "live").unlink()
            (runtime / "live").symlink_to(Path(folder), target_is_directory=True)
            with self.assertRaisesRegex(RuntimeError, "runtime/releases"):
                weekly_lan.confirmed_release(runtime)

    def test_dedicated_nginx_is_opt_in_and_does_not_expose_the_dashboard(self):
        compose = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
        service = compose["services"]["weekly-screen"]
        self.assertEqual(service["profiles"], ["weekly-screen"])
        self.assertNotIn("env_file", service)
        self.assertIn("127.0.0.1:8081", service["ports"][0])
        self.assertTrue(all(volume.endswith(":ro") for volume in service["volumes"]))
        conf = (REPO / "docker/weekly-screen.conf").read_text(encoding="utf-8")
        self.assertIn('"$time_iso8601"', conf)
        self.assertIn("deny all;", conf)
        self.assertNotIn("proxy_pass", conf)
        self.assertNotIn("/runtime", conf)
        shell = (REPO / "docker/weekly-screen.sh").read_text(encoding="utf-8")
        self.assertIn("0 * * * *", shell)
        self.assertIn("state/.weekly-screen.lock", shell)
        self.assertNotIn("state/.docker-update.lock", shell)
        self.assertIn("pipeline.weekly_hourly", shell)
        self.assertNotIn("timedatectl", shell)
        self.assertNotIn("docker/update.sh", shell)


if __name__ == "__main__":
    unittest.main()
