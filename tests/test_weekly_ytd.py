"""YTD comparison must use calendar dates, never whole prior-year buckets."""
from datetime import date
import unittest

import pandas as pd

from pipeline.weekly_standalone import build_payload
from pipeline.weekly_ytd import add_comparisons


def row(year, stamp, amount):
    return {"Год ввода по Мосстату": year, "Дата ввода по Мосстату": stamp,
            "category_жилое": amount, "category_моп": 0,
            "category_нежилое_в_жилом": 0, "category_нежилое_отдельное": 0,
            "Общая площадь_measured": True}


def result(rows, cutoff, year):
    frame = pd.DataFrame(rows)
    frame["source_file"] = "monitoring_2_0_" + cutoff.replace("-", "") + ".xlsx"
    payload = build_payload({"load_monitoring_2_0": {"rv": frame}, "load_vvod_static": {}})
    return payload["series"][str(year)]["total"]["weeks"][-1]["yearComparison"]


class WeeklyYtdTests(unittest.TestCase):
    def test_partial_week_uses_the_same_calendar_date_and_excludes_later_days(self):
        comparison = result([row(2026, date(2026, 1, 1), 50), row(2026, date(2026, 3, 4), 100),
                             row(2025, date(2025, 1, 5), 100), row(2025, date(2025, 3, 5), 900)],
                            "2026-03-04", 2026)
        self.assertEqual(comparison["currentStart"], "2026-01-01")
        self.assertEqual(comparison["currentEnd"], "2026-03-04")
        self.assertEqual(comparison["previousStart"], "2025-01-01")
        self.assertEqual(comparison["previousEnd"], "2025-03-04")
        self.assertEqual(comparison["currentM2"], 150)
        self.assertEqual(comparison["previousM2"], 100)
        self.assertEqual(comparison["status"], "available")
        self.assertEqual(comparison["changePct"], 50)

    def test_leap_day_maps_to_february_28_and_does_not_include_march(self):
        comparison = result([row(2024, date(2024, 2, 29), 150), row(2023, date(2023, 2, 28), 100),
                             row(2023, date(2023, 3, 1), 700)], "2024-02-29", 2024)
        self.assertEqual(comparison["previousEnd"], "2023-02-28")
        self.assertEqual(comparison["previousM2"], 100)
        self.assertEqual(comparison["changePct"], 50)

    def test_missing_year_and_zero_base_never_become_an_invented_percentage(self):
        missing = result([row(2026, date(2026, 2, 1), 10)], "2026-02-01", 2026)
        self.assertEqual(missing["status"], "missing_year")
        self.assertIsNone(missing["changePct"])
        zero = result([row(2026, date(2026, 2, 1), 10), row(2025, date(2025, 1, 1), 0)], "2026-02-01", 2026)
        self.assertEqual(zero["status"], "zero_base")
        self.assertIsNone(zero["changePct"])
        current_zero = result([row(2026, date(2026, 2, 1), 0), row(2025, date(2025, 1, 1), 100)], "2026-02-01", 2026)
        self.assertEqual(current_zero["changePct"], -100)

    def test_undated_zero_is_valid_but_unallocated_nonzero_or_unknown_area_blocks_comparison(self):
        base = [row(2026, date(2026, 2, 1), 100), row(2025, date(2025, 1, 1), 100)]
        valid = result([*base, row(2025, None, 0)], "2026-02-01", 2026)
        self.assertEqual(valid["changePct"], 0)
        unallocated = result([*base, row(2025, None, 10)], "2026-02-01", 2026)
        self.assertEqual(unallocated["status"], "missing_dates")
        self.assertIsNone(unallocated["changePct"])
        incomplete = result([*base, row(2025, date(2025, 1, 2), None)], "2026-02-01", 2026)
        self.assertEqual(incomplete["status"], "missing_area")
        self.assertIsNone(incomplete["changePct"])

    def test_incomplete_prior_source_does_not_supply_a_full_year_denominator(self):
        rv = pd.DataFrame([row(2026, date(2026, 1, 1), 100), row(2025, date(2025, 1, 1), 100)])
        series = {"2026": {"total": {"weeks": [{"end": "2026-12-31", "cumulativeM2": 100}]}}}
        add_comparisons(rv, series, source_date="2025-06-01")
        self.assertEqual(series["2026"]["total"]["weeks"][0]["yearComparison"]["status"], "missing_period")

    def test_comparison_uses_the_same_classified_areas_as_the_published_total(self):
        previous = row(2025, date(2025, 1, 1), 100)
        previous["Общая площадь_measured"] = False
        comparison = result([row(2026, date(2026, 2, 1), 150), previous], "2026-02-01", 2026)
        self.assertEqual(comparison["currentM2"], 150)
        self.assertEqual(comparison["previousM2"], 100)
        self.assertEqual(comparison["changePct"], 50)


if __name__ == "__main__":
    unittest.main()
