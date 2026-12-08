"""Closed Monday intervals, reconciled structure and private aggregate export."""
from datetime import date
import json
import unittest

import pandas as pd

from pipeline.weekly_standalone import build_payload


def row(stamp, *, housing=0, mop=0, embedded=0, nonres=0, subtype="МКД", industry="Жилые объекты", renovation="нет"):
    return {"Год ввода по Мосстату": stamp.year, "Дата ввода по Мосстату": stamp,
            "category_жилое": housing, "category_моп": mop, "category_нежилое_в_жилом": embedded,
            "category_нежилое_отдельное": nonres, "Подтип объекта": subtype, "Отрасли": industry,
            "Инвестор для Реновации": renovation, "source_file": "monitoring_2_0_20261208.xlsx",
            "Адрес": "secret-object-address", "№ РВ": "secret-permit"}


def payload(rows, source="20261208"):
    frame = pd.DataFrame(rows)
    frame["source_file"] = "monitoring_2_0_" + source + ".xlsx"
    return build_payload({"load_monitoring_2_0": {"rv": frame}, "load_vvod_static": {}})


class MondayStructureTests(unittest.TestCase):
    def test_closed_monday_window_and_every_identity_use_the_admitted_categories(self):
        data = payload([
            row(date(2026, 11, 30), housing=100, mop=20),  # opening Monday included
            row(date(2026, 12, 1), housing=200, mop=50, renovation=" Да "),
            row(date(2026, 12, 7), embedded=30, renovation="да"),  # closing Monday excluded from delta
            row(date(2026, 12, 7), housing=10, subtype="ИЖС"),
            row(date(2026, 12, 7), housing=5, subtype="не указан"),
            row(date(2026, 12, 7), nonres=80, industry="Административно-деловые объекты"),
            row(date(2026, 12, 7), nonres=40, industry="Школы и ДОУ"),
            row(date(2026, 12, 7), nonres=7, industry="Неизвестная отрасль"),
            row(date(2026, 12, 8), nonres=900, industry="Склады"),  # included in YTD, outside closed Monday delta
            row(date(2025, 12, 7), housing=200),
        ])
        structure = data["structure"]
        values = {r["id"]: r for r in structure["rows"]}
        self.assertEqual(structure["asOf"], "2026-12-08")
        self.assertEqual(structure["periodEnd"], "2026-12-07")
        self.assertEqual(structure["periodStart"], "2026-11-30")
        self.assertEqual(values["total"]["cumulativeM2"], 1442)
        self.assertEqual(values["total"]["changeM2"], 370)
        for field in ("cumulativeM2", "changeM2", "renovationM2", "renovationChangeM2"):
            val = lambda key: values[key][field]
            self.assertAlmostEqual(val("total"), val("housing_objects") + val("nonres_objects"))
            self.assertAlmostEqual(val("housing_objects"), val("housing_total") + val("nonres_in_housing"))
            self.assertAlmostEqual(val("total"), val("housing_total") + val("nonres_total"))
            self.assertAlmostEqual(val("housing_total"), val("mkd_total") + val("izhs") + val("other_housing"))
            self.assertAlmostEqual(val("mkd_total"), val("mkd_residential") + val("mop"))
            self.assertAlmostEqual(val("nonres_total"), val("nonres_objects") + val("nonres_in_housing"))
        self.assertEqual(values["housing_objects"]["renovationM2"], 280)
        self.assertEqual(values["offices"]["changeM2"], 0)
        self.assertEqual(values["social"]["changeM2"], 0)
        self.assertEqual(values["other"]["changeM2"], 0)
        self.assertEqual(values["warehouses"]["changeM2"], 0)
        self.assertAlmostEqual(structure["yearComparison"]["changePct"], 621)
        for metrics in data["series"].values():
            for index, week in enumerate(metrics["total"]["weeks"]):
                parts = {r["id"]: r for r in week["structure"]["rows"]}
                self.assertEqual(week["structure"]["asOf"], week["end"])
                for key, metric in (("total", "total"), ("housing_total", "housing"), ("nonres_total", "nonresidential")):
                    self.assertAlmostEqual(parts[key]["cumulativeM2"], metrics[metric]["weeks"][index]["cumulativeM2"])
        self.assertNotIn("secret-object", json.dumps(structure))
        self.assertNotIn("secret-permit", json.dumps(structure))

    def test_january_clips_prior_monday_to_the_reporting_year_and_real_zeros_stay_valid(self):
        structure = payload([row(date(2026, 1, 1), housing=20), row(date(2026, 1, 5)),
                             row(date(2025, 12, 31), housing=1000)], "20260106")["structure"]
        self.assertEqual(structure["periodStart"], "2025-12-29")
        self.assertEqual(structure["periodEnd"], "2026-01-05")
        total = next(r for r in structure["rows"] if r["id"] == "total")
        self.assertEqual(total["cumulativeM2"], 20)
        self.assertEqual(total["changeM2"], 20)

    def test_monday_source_uses_that_monday_and_missing_renovation_does_not_invent_zero(self):
        frame = pd.DataFrame([row(date(2026, 12, 7), housing=10)]).drop(columns=["Инвестор для Реновации"])
        frame["source_file"] = "monitoring_2_0_20261207.xlsx"
        structure = build_payload({"load_monitoring_2_0": {"rv": frame}, "load_vvod_static": {}})["structure"]
        self.assertEqual(structure["asOf"], "2026-12-07")
        self.assertFalse(structure["renovationAvailable"])
        self.assertTrue(all(r["renovationM2"] is None and r["renovationChangeM2"] is None for r in structure["rows"]))

    def test_new_year_uses_selected_year_without_importing_prior_year_into_growth(self):
        structure = payload([row(date(2026, 12, 28), housing=50), row(date(2027, 1, 1), housing=100)], "20270101")["structure"]
        self.assertEqual(structure["year"], 2027)
        self.assertEqual(structure["asOf"], "2027-01-01")
        self.assertEqual(structure["periodEnd"], "2026-12-28")
        total = next(r for r in structure["rows"] if r["id"] == "total")
        self.assertEqual(total["cumulativeM2"], 100)
        self.assertEqual(total["changeM2"], 0)

    def test_after_monday_objects_update_ytd_without_changing_the_closed_week(self):
        structure = payload([row(date(2026, 12, 8), housing=100)])["structure"]
        self.assertTrue(structure["available"])
        total = next(r for r in structure["rows"] if r["id"] == "total")
        self.assertEqual(total["cumulativeM2"], 100)
        self.assertTrue(all(r["changeM2"] == 0 for r in structure["rows"]))

    def test_first_days_of_january_still_show_the_same_ytd_as_the_first_slide(self):
        structure = payload([row(date(2027, 1, 1), housing=100)], "20270101")["structure"]
        self.assertTrue(structure["available"])
        self.assertEqual(structure["asOf"], "2027-01-01")
        self.assertEqual(next(r for r in structure["rows"] if r["id"] == "total")["cumulativeM2"], 100)

    def test_growth_matches_the_monday_to_sunday_bar_and_never_takes_the_next_monday(self):
        data = payload([row(date(2026, 11, 30), housing=7), row(date(2026, 12, 6), nonres=13),
                        row(date(2026, 12, 7), housing=10000)])
        closed = next(w for w in data["series"]["2026"]["total"]["weeks"] if w["end"] == "2026-12-06")
        for structure in (data["structure"], closed["structure"]):
            total = next(r for r in structure["rows"] if r["id"] == "total")
            self.assertEqual(structure["periodStart"], "2026-11-30")
            self.assertEqual(structure["periodEnd"], "2026-12-07")
            self.assertEqual(total["changeM2"], 20)
            self.assertEqual(total["changeM2"], closed["weekM2"])


if __name__ == "__main__":
    unittest.main()
