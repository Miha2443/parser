"""LAN details reconcile with every chart week without exporting raw columns."""
from datetime import date
import json
import unittest

import pandas as pd

from pipeline.weekly_standalone import build_payload
from tests.test_weekly_structure import row


class WeeklyObjectTests(unittest.TestCase):
    def test_details_are_opt_in_and_each_group_reconciles_including_split_rows(self):
        rows = [row(date(2026, 11, 30), housing=100, mop=20, nonres=7, renovation="да"),
                row(date(2026, 12, 6), nonres=50), row(date(2026, 12, 7), housing=200),
                row(date(2025, 12, 1), housing=10)]
        rows[0].update({"Наименование объекта": "Source description", "Адрес": "Source address",
                        "Округ": "ЮАО", "Район": "Район", "Количество квартир": 25,
                        "internal_note": "never-export-this", "ИНН Застройщика": "secret-tax-id"})
        frame = pd.DataFrame(rows)
        frame["source_file"] = "monitoring_2_0_20261208.xlsx"
        data = {"load_monitoring_2_0": {"rv": frame}, "load_vvod_static": {}}
        self.assertNotIn("objects", build_payload(data))
        payload = build_payload(data, include_objects=True)
        records = payload["objects"]["records"]
        self.assertEqual(len(records), 5)
        self.assertEqual(len({r["id"] for r in records}), len(records))
        self.assertEqual(next(r for r in records if r["areaM2"] == 120)["flats"], 25)
        for year, metrics in payload["series"].items():
            for index, week in enumerate(metrics["total"]["weeks"]):
                for group in ("housing", "nonresidential"):
                    actual = sum(r["areaM2"] for r in records if r["year"] == int(year) and r["week"] == week["id"] and r["group"] == group)
                    self.assertAlmostEqual(actual, metrics[group]["weeks"][index]["weekM2"])
        encoded = json.dumps(payload["objects"])
        self.assertNotIn("never-export-this", encoded)
        self.assertNotIn("secret-tax-id", encoded)
        self.assertNotIn('"permit"', encoded)

    def test_real_zero_buildings_are_kept_linear_zeroes_and_undated_rows_are_not_misassigned(self):
        zero = row(date(2026, 12, 7), housing=0)
        zero.update({"Группировка": "Жилье", "Общая площадь_measured": True})
        unknown = row(date(2026, 12, 7), nonres=0, subtype="Социалка", industry="Школы")
        unknown["Общая площадь_measured"] = False
        road = row(date(2026, 12, 7), nonres=0, subtype="Линейный объект", industry="Улицы и дороги")
        road["Протяженность"] = 3.2
        undated = row(date(2026, 12, 7), housing=10)
        undated["Дата ввода по Мосстату"] = None
        frame = pd.DataFrame([zero, unknown, road, undated])
        frame["source_file"] = "monitoring_2_0_20261208.xlsx"
        records = build_payload({"load_monitoring_2_0": {"rv": frame}, "load_vvod_static": {}}, include_objects=True)["objects"]["records"]
        self.assertEqual(len(records), 2)
        self.assertTrue(next(r for r in records if r["group"] == "housing")["areaKnown"])
        self.assertFalse(next(r for r in records if r["group"] == "nonresidential")["areaKnown"])


if __name__ == "__main__":
    unittest.main()
