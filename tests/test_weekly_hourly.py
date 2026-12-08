"""Hourly downloads, atomic display publication and loss-safe daily archives."""
from datetime import datetime, timezone, timedelta
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import requests

from pipeline import weekly_hourly as hourly
from tests.test_weekly_standalone import fixture


ZONE = timezone(timedelta(hours=3))


class FrozenTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 8, 10, 2, tzinfo=ZONE).astimezone(tz)


def snapshot(storage, day, hour):
    identifier = f"{hour:02d}0000_000000_0123456789ab"
    path = storage / "current" / day / identifier
    path.mkdir(parents=True)
    workbook = path / ("monitoring_2_0_" + day.replace("-", "") + ".xlsx")
    workbook.write_bytes(f"workbook-{day}-{hour}".encode())
    (path / "index.html").write_text(f"page-{day}-{hour}", encoding="utf-8")
    metadata = {"schemaVersion": 1, "id": identifier, "day": day,
                "collectedAt": f"{day}T{hour:02d}:00:00+03:00",
                "files": {file.name: {"size": file.stat().st_size, "sha256": hourly.digest(file)}
                          for file in (workbook, path / "index.html")}}
    (path / "snapshot.json").write_text(json.dumps(metadata), encoding="utf-8")
    return path


class WeeklyHourlyTests(unittest.TestCase):
    def test_only_old_recognized_temporary_downloads_are_removed(self):
        with TemporaryDirectory() as folder:
            storage = Path(folder)
            old = storage / ".staging/hourly-abcdefgh"
            unknown = storage / ".staging/hourly-abcd1234"
            fresh = storage / ".staging/hourly-newabcde"
            now = datetime.now(ZONE)
            for path in (old, unknown, fresh):
                path.mkdir(parents=True)
            (old / "monitoring_2_0_20261207.xlsx.tmp").write_bytes(b"incomplete")
            (unknown / "notes.txt").write_text("keep")
            (fresh / "monitoring_2_0_20261208.xlsx").write_bytes(b"keep")
            for path in (old, unknown):
                os.utime(path, (now.timestamp() - 90000, now.timestamp() - 90000))
            hourly.clean_abandoned_downloads(storage, now)
            self.assertFalse(old.exists())
            self.assertTrue((unknown / "notes.txt").exists());self.assertTrue(fresh.exists())

    def test_keep_all_hours_today_and_only_the_latest_daily_version_forever(self):
        with TemporaryDirectory() as folder:
            storage = Path(folder)
            (storage / "index.html").write_text("live-page")
            yesterday = [snapshot(storage, "2026-12-07", hour) for hour in range(24)]
            earlier = snapshot(storage, "2026-12-06", 22)
            hourly.archive_days(storage, "2026-12-07")
            self.assertTrue(all(path.exists() for path in yesterday))
            self.assertEqual(len(list((storage / "archive/2026-12-06").iterdir())), 1)
            today = snapshot(storage, "2026-12-08", 0)
            hourly.archive_days(storage, "2026-12-08")
            archived = list((storage / "archive/2026-12-07").iterdir())
            self.assertEqual([path.name for path in archived], [yesterday[-1].name])
            self.assertEqual((archived[0] / "index.html").read_text(), "page-2026-12-07-23")
            self.assertTrue(today.exists())
            self.assertFalse((storage / "current/2026-12-07").exists())
            self.assertEqual((storage / "index.html").read_text(), "live-page")
            hourly.archive_days(storage, "2026-12-08")
            self.assertEqual(len(list((storage / "archive/2026-12-06").iterdir())), 1)
            self.assertEqual(len(list((storage / "archive/2026-12-07").iterdir())), 1)
            # Recover a leftover earlier snapshot without replacing a later archive.
            leftover = snapshot(storage, "2026-12-07", 12)
            hourly.archive_days(storage, "2026-12-08")
            self.assertFalse(leftover.exists())
            self.assertTrue(archived[0].exists())

    def test_archive_survives_days_without_runs_and_keeps_unverified_files(self):
        with TemporaryDirectory() as folder:
            storage = Path(folder)
            good = snapshot(storage, "2026-12-04", 21)
            damaged = snapshot(storage, "2026-12-04", 23)
            (damaged / "index.html").write_text("corrupt")
            note = storage / "current/2026-12-04/operator-notes"
            note.mkdir();(note / "important.txt").write_text("keep")
            hourly.archive_days(storage, "2026-12-08")
            self.assertTrue((storage / "archive/2026-12-04" / good.name).exists())
            self.assertTrue(damaged.exists());self.assertTrue((note / "important.txt").exists())
            with self.assertRaises(ValueError):
                hourly.remove_snapshot(storage, note, "2026-12-04")
            with self.assertRaises(ValueError):
                hourly.managed_path(storage, storage.parent / "outside")

    def test_midnight_rollover_still_runs_when_the_new_download_fails(self):
        with TemporaryDirectory() as folder:
            storage = Path(folder)
            first = snapshot(storage, "2026-12-07", 1)
            latest = snapshot(storage, "2026-12-07", 23)
            (storage / "index.html").write_text("last-good-page")
            with patch.object(hourly, "download_monitoring", side_effect=requests.ConnectionError("offline")):
                with self.assertRaises(requests.ConnectionError):
                    hourly.update(storage, "2026-12-08T00:00:00+03:00")
            self.assertFalse(first.exists())
            self.assertTrue((storage / "archive/2026-12-07" / latest.name).exists())
            self.assertEqual((storage / "index.html").read_text(), "last-good-page")
            self.assertEqual(list((storage / ".staging").iterdir()), [])

    def test_failed_archive_move_never_deletes_the_hourly_originals(self):
        with TemporaryDirectory() as folder:
            storage = Path(folder)
            originals = [snapshot(storage, "2026-12-07", hour) for hour in (1, 23)]
            with patch.object(hourly.os, "replace", side_effect=OSError("archive unavailable")), self.assertRaises(OSError):
                hourly.archive_days(storage, "2026-12-08")
            for path in originals:
                self.assertEqual(len(list(path.iterdir())), 3)
                hourly.snapshot_info(storage, path, "2026-12-07")

    def test_fresh_download_uses_a_private_source_path_and_keeps_workbook_html_and_manifest(self):
        with TemporaryDirectory() as folder:
            storage = Path(folder)
            data = fixture()
            data["load_monitoring_2_0"]["rv"]["source_file"] = "monitoring_2_0_20261208.xlsx"
            def download(target):
                target.write_bytes(b"fresh validated workbook")
                return "https://docs.google.com/export"
            with patch.object(hourly, "datetime", FrozenTime), patch.object(hourly, "download_monitoring", side_effect=download), patch.object(hourly, "DataAccess") as access:
                access.return_value.load_monitoring_2_0.return_value = data["load_monitoring_2_0"]
                access.return_value.load_vvod_static.return_value = {}
                result = hourly.update(storage, "2026-12-08T10:00:00+03:00", static_root=storage / "static")
                context = access.call_args.args[0]
                self.assertFalse(context.use_marts);self.assertFalse(context.require_marts)
                source = access.return_value.load_monitoring_2_0.call_args.kwargs["source_path"]
                self.assertTrue(source.is_relative_to(storage / ".staging"))
            self.assertEqual(result["slot"], "2026-12-08T10:00:00+03:00")
            self.assertEqual(result["collectedAt"], "2026-12-08T10:02:00+03:00")
            saved = storage / "current/2026-12-08" / result["id"]
            info = hourly.snapshot_info(storage, saved, "2026-12-08")
            self.assertEqual(len(list(saved.iterdir())), 3)
            self.assertIn("monitoring_2_0_20261208.xlsx", info["files"])
            live = (storage / "index.html").read_text(encoding="utf-8")
            self.assertIn('"collectedAt":"2026-12-08T10:02:00+03:00"', live)
            self.assertIn("private-object-address", live)
            self.assertEqual(live, (saved / "index.html").read_text(encoding="utf-8"))
            embedded = json.loads(re.search(r'id="weekly-data">(.*?)</script>', live).group(1))
            self.assertTrue(embedded["structure"]["available"])
            self.assertTrue(embedded["objects"]["records"])
            self.assertEqual(embedded["structure"]["asOf"], "2026-12-08")
            self.assertEqual(embedded["structure"]["periodEnd"], "2026-12-07")
            self.assertEqual(embedded["structure"]["sourceDate"], embedded["sourceDate"])
            self.assertIn('id="structure-slide"', live)

    def test_invalid_new_data_or_failed_page_replace_never_blanks_the_working_screen(self):
        for failure in ("parse", "replace"):
            with self.subTest(failure=failure), TemporaryDirectory() as folder:
                storage = Path(folder);(storage / "index.html").write_text("old")
                def download(target):
                    target.write_bytes(b"new");return "https://docs.google.com/export"
                with patch.object(hourly, "datetime", FrozenTime), patch.object(hourly, "download_monitoring", side_effect=download), patch.object(hourly, "DataAccess") as access:
                    access.return_value.load_monitoring_2_0.return_value = fixture()["load_monitoring_2_0"]
                    access.return_value.load_vvod_static.return_value = {}
                    target = "build_payload" if failure == "parse" else "write_page"
                    with patch.object(hourly, target, side_effect=ValueError("broken")), self.assertRaises(ValueError):
                        hourly.update(storage, "2026-12-08T10:00:00+03:00")
                self.assertEqual((storage / "index.html").read_text(), "old")
                self.assertEqual(list((storage / ".staging").iterdir()), [])

    def test_download_rejects_login_pages_and_network_errors_before_publication(self):
        with TemporaryDirectory() as folder:
            target = Path(folder) / "monitoring_2_0_20261208.xlsx"
            response = SimpleNamespace(url="https://accounts.google.com", headers={"content-type": "text/html"}, raise_for_status=lambda: None)
            with patch.object(hourly.requests, "get", return_value=response):
                with self.assertRaises(ValueError):
                    hourly.download_monitoring(target)
            self.assertFalse(target.exists())
            with patch.object(hourly.requests, "get", side_effect=requests.Timeout("timeout")), self.assertRaises(requests.Timeout):
                hourly.download_monitoring(target)


if __name__ == "__main__":
    unittest.main()
