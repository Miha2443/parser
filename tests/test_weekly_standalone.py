"""Single-file display must preserve the admitted weekly facts and embed safely."""
from datetime import date
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

from pipeline.weekly_commissioning import catalog, report
from pipeline.weekly_standalone import build_payload, main, render_html, write_html


def fixture():
    def row(year, stamp, housing=0, nonres=0, renovation="нет"):
        return {"Год ввода по Мосстату": year, "Дата ввода по Мосстату": stamp,
                "category_жилое": housing, "category_моп": housing / 2,
                "category_нежилое_в_жилом": 0, "category_нежилое_отдельное": nonres,
                "source_file": "monitoring_2_0_20261125.xlsx", "Адрес": "private-object-address", "Инвестор для Реновации": renovation}
    return {"load_monitoring_2_0": {"rv": pd.DataFrame([
        row(2026, date(2026, 11, 1), housing=100000, renovation=" Да "), row(2026, date(2026, 11, 25), nonres=30000, renovation="да"),
        row(2026, None), row(2025, date(2025, 11, 24), housing=120000),
    ])}, "load_vvod_static": {}}


class StandaloneWeeklyTests(unittest.TestCase):
    def test_export_matches_canonical_weekly_and_cumulative_series_for_each_filter(self):
        data = fixture()
        payload = build_payload(data, generated_at="2026-12-05T00:00:00+00:00")
        self.assertEqual(payload["years"], [2026, 2025])
        self.assertEqual(payload["sourceDate"], "2026-11-25")
        self.assertEqual([metric["label"] for metric in payload["metrics"]], ["Всего", "Жильё", "Нежильё"])
        for year in payload["years"]:
            for metric in payload["metrics"]:
                source = report(data, catalog(data), year=year, metric="housing_total" if metric["id"] == "housing" else metric["id"])
                exported = payload["series"][str(year)][metric["id"]]
                self.assertEqual([{key: week[key] for key in original} for week, original in zip(exported["weeks"], source["weeks"])], source["weeks"])
                self.assertAlmostEqual(sum(week["weekM2"] for week in exported["weeks"]), exported["weeks"][-1]["cumulativeM2"])
                self.assertAlmostEqual(exported["weeks"][-1]["cumulativeM2"] + exported["undatedM2"], exported["registryM2"])
            parts = payload["series"][str(year)]
            for total, housing, nonres in zip(parts["total"]["weeks"], parts["housing"]["weeks"], parts["nonresidential"]["weeks"]):
                self.assertAlmostEqual(total["weekM2"], housing["weekM2"] + nonres["weekM2"])
        self.assertEqual(payload["schemaVersion"], 3)
        self.assertTrue(payload["housingIncludesMop"])
        self.assertTrue(payload["renovationFlagAvailable"])
        house = payload["series"]["2026"]["housing"]["weeks"]
        self.assertEqual(house[-1]["livingCumulativeM2"], 100000)
        self.assertEqual(house[-1]["renovationCumulativeM2"], 150000)
        self.assertEqual(house[-1]["renovationLivingCumulativeM2"], 100000)
        self.assertEqual(house[-1]["renovationWeekM2"], 0)
        comparison = payload["series"]["2026"]["total"]["weeks"][-1]["yearComparison"]
        self.assertEqual(comparison["currentM2"], 180000)
        self.assertEqual(comparison["previousM2"], 180000)
        self.assertEqual(comparison["changePct"], 0)
        self.assertTrue(all(week["renovationCumulativeM2"] == 0 for week in payload["series"]["2025"]["housing"]["weeks"]))
        html = render_html(payload)
        self.assertNotIn("private-object-address", html)
        self.assertNotIn("__WEEKLY_INPUT_DATA__", html)
        self.assertNotRegex(html, r'<(?:script|link|img)[^>]+(?:src|href)=["\']https?://')
        self.assertIn("connect-src 'none'", html)

    def test_json_embedding_prevents_closing_script_and_still_round_trips(self):
        payload = build_payload(fixture())
        payload["region"] = '</script><img src=x onerror=alert(1)>\u2028&'
        html = render_html(payload)
        embedded = re.search(r'<script type="application/json" id="weekly-data">(.*?)</script>', html, re.S).group(1)
        self.assertNotIn("<", embedded)
        self.assertEqual(json.loads(embedded), payload)
        with TemporaryDirectory() as folder:
            target = Path(folder) / "Ввод.html"
            self.assertEqual(write_html(target, html).read_text(encoding="utf-8"), html)

    def test_missing_source_and_nonfinite_data_do_not_export_successful_empty_screen(self):
        with self.assertRaises(ValueError):
            build_payload({"load_monitoring_2_0": {"rv": pd.DataFrame()}})
        with self.assertRaises(ValueError):
            render_html({"value": float("nan")})

    def test_missing_renovation_column_is_unknown_and_not_an_invented_zero(self):
        data = fixture()
        data["load_monitoring_2_0"]["rv"] = data["load_monitoring_2_0"]["rv"].drop(columns="Инвестор для Реновации")
        payload = build_payload(data)
        self.assertFalse(payload["renovationFlagAvailable"])
        self.assertTrue(all(week["renovationWeekM2"] is None and week["renovationLivingCumulativeM2"] is None for week in payload["series"]["2026"]["housing"]["weeks"]))

    def test_stdout_mode_is_a_complete_html_document_without_log_prefix(self):
        data, output, diagnostics = fixture(), StringIO(), StringIO()
        with patch("pipeline.weekly_standalone.DataAccess") as access, redirect_stdout(output), redirect_stderr(diagnostics):
            access.return_value.load_monitoring_2_0.return_value = data["load_monitoring_2_0"]
            access.return_value.load_vvod_static.return_value = data["load_vvod_static"]
            main(["--stdout"])
        self.assertTrue(output.getvalue().startswith("<!doctype html>"))
        self.assertTrue(output.getvalue().endswith("</html>\n"))
        self.assertIn("source date=2026-11-25", diagnostics.getvalue())


if __name__ == "__main__":
    unittest.main()
