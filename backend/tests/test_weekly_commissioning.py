"""Weekly accounting, calendar edges, annual control and role-separated details."""
from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.auth import AuthSettings, graph_path, install_auth
from backend.profile_service import FilterUnavailable, SourceUnavailable
from backend.viewer_payload import viewer_payload
from backend.weekly_commissioning_routes import create_router, export_workbook
from pipeline.annual_calculations import annual_headline_frame
from pipeline.weekly_commissioning import catalog, periods, report


def fixture():
    def row(stamp, year=2023, housing=0, standalone=0, address="Адрес"):
        return {"Год ввода по Мосстату": year, "Дата ввода по Мосстату": stamp,
                "Дата РВ по документу": date(year, 1, 1), "category_жилое": housing, "category_моп": 0,
                "category_нежилое_в_жилом": 0, "category_нежилое_отдельное": standalone,
                "Адрес": address, "Наименование объекта": "Объект", "Группа компаний": "Застройщик",
                "Группировка": "Жилье" if housing else "Нежилье", "Жилая площадь": housing,
                "Общая площадь": housing + standalone, "Отрасли": "Жилые объекты" if housing else "Школы",
                "source_file": "monitoring_2_0_20261204.xlsx", "source_sheet": "Реестр РВ"}
    return {"load_monitoring_2_0": {"rv": pd.DataFrame([
        row(date(2023, 8, 28), housing=1e6), row(date(2023, 9, 4), housing=1e5),
        row(None, standalone=2e5), row(date(2023, 1, 1), standalone=5e4),
        row(date(2022, 12, 31), standalone=3e4),
        row(date(2024, 2, 29), year=2024, housing=2e5),
        row(date(2024, 12, 30), year=2024, standalone=1e5),
    ])}, "load_vvod_static": {
        "msk_total": pd.DataFrame([{"year": 2023, "жильё": 1.1}, {"year": 2024, "жильё": .2}]),
        "msk_nonres": pd.DataFrame([{"year": 2023, "нежильё": .28, "нежилые_в_жилье": 0}, {"year": 2024, "нежильё": .1, "нежилые_в_жилье": 0}]),
    }, "load_monitoring_2011_2026_static": {"housing_areas": pd.DataFrame([
        {"year": 2023, "housing_source_gross_value": 1600, "housing_source_living_value": 1100},
        {"year": 2024, "housing_source_gross_value": 200, "housing_source_living_value": 200},
    ])}}


class WeeklyCalculationTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture()
        self.options = catalog(self.data)

    def test_week_35_to_36_accumulates_and_growth_is_exactly_week_flow(self):
        first = report(self.data, self.options, year=2023, week="2023-W35", metric="housing")
        second = report(self.data, self.options, year=2023, week="2023-W36", metric="housing")
        self.assertEqual(first["summary"]["valueM2"], 1e6)
        self.assertEqual(second["summary"]["valueM2"], 1.1e6)
        self.assertEqual(second["summary"]["weekM2"], 1e5)
        self.assertEqual(second["summary"]["previousM2"], 1e6)
        weekly = report(self.data, self.options, year=2023, week="2023-W36", mode="week", metric="housing")
        self.assertEqual(weekly["summary"]["valueM2"], 1e5)
        self.assertEqual(weekly["summary"]["records"], 1)
        self.assertTrue(second["reconciliation"]["balanced"])

    def test_weekly_stack_preserves_housing_mop_and_nonresidential_source_areas(self):
        rv = self.data["load_monitoring_2_0"]["rv"]
        rv.loc[0, "category_моп"] = 250000
        for metric in ("total", "housing", "nonresidential"):
            result = report(self.data, self.options, year=2023, metric=metric)
            week = next(row for row in result["weeks"] if row["id"] == "2023-W35")
            self.assertEqual((week["housingM2"], week["livingM2"], week["nonresidentialM2"]), (1250000, 1000000, 0))
            if metric == "total":
                for row in result["weeks"]:
                    self.assertAlmostEqual(row["housingM2"] + row["nonresidentialM2"], row["weekM2"])

    def test_header_composition_uses_exact_renovation_flag_and_latest_observed_week(self):
        rv = self.data["load_monitoring_2_0"]["rv"]
        rv["Инвестор для Реновации"] = "нет"
        rv.loc[0, "Инвестор для Реновации"] = " Да "
        rv.loc[0, "category_моп"] = 250000
        result = report(self.data, self.options, year=2023, week="2023-W35", mode="week")
        weekly, cumulative = result["composition"]["weekly"], result["composition"]["cumulative"]
        self.assertEqual((weekly["housingM2"], weekly["livingM2"], weekly["renovationM2"], weekly["renovationLivingM2"]), (1250000, 1000000, 1250000, 1000000))
        self.assertEqual(cumulative["totalM2"], 1300000)
        self.assertEqual(report(self.data, self.options, year=2023, mode="week")["week"], "2023-W36")
        rv.drop(columns=["Инвестор для Реновации"], inplace=True)
        self.assertIsNone(report(self.data, self.options, year=2023)["composition"]["weekly"]["renovationM2"])

    def test_year_comparison_matches_weekdays_of_partial_week_in_both_display_modes(self):
        rv = self.data["load_monitoring_2_0"]["rv"]
        extra = []
        for year, stamp, area in ((2023, date(2023, 9, 8), 900000), (2024, date(2024, 9, 4), 300000), (2024, date(2024, 9, 6), 700000)):
            row = rv.iloc[0].copy()
            row["Год ввода по Мосстату"], row["Дата ввода по Мосстату"], row["category_жилое"] = year, stamp, area
            extra.append(row)
        rv = pd.concat([rv, pd.DataFrame(extra)], ignore_index=True)
        rv["source_file"] = "monitoring_2_0_20240904.xlsx"
        self.data["load_monitoring_2_0"]["rv"] = rv
        result = report(self.data, self.options, year=2024, week="2024-W36", metric="housing")
        c = result["weekComparison"]
        self.assertEqual((c["currentStart"], c["currentEnd"], c["previousStart"], c["previousEnd"]),
                         ("2024-09-02", "2024-09-04", "2023-09-04", "2023-09-06"))
        self.assertEqual((c["status"], c["currentM2"], c["previousM2"], c["changeM2"], c["changePct"]), ("available", 300000, 100000, 200000, 200))
        self.assertEqual(result["summary"]["valueM2"], 500000)
        self.assertEqual(report(self.data, self.options, year=2024, week="2024-W36", metric="housing", mode="week")["weekComparison"], c)
        rv.loc[rv["Дата ввода по Мосстату"].eq(date(2023, 9, 4)), "category_жилое"] = float("nan")
        c = report(self.data, self.options, year=2024, week="2024-W36", metric="housing")["weekComparison"]
        self.assertEqual(c["status"], "missing_area")
        self.assertIsNone(c["changePct"])

    def test_year_comparison_handles_zero_base_missing_year_and_iso_year_boundary(self):
        zero_base = report(self.data, self.options, year=2024, week="2024-W09", metric="housing")["weekComparison"]
        self.assertEqual((zero_base["status"], zero_base["previousM2"], zero_base["changeM2"]), ("available", 0, 200000))
        self.assertIsNone(zero_base["changePct"])
        decline = report(self.data, self.options, year=2024, week="2024-W35", metric="housing")["weekComparison"]
        self.assertEqual((decline["previousM2"], decline["currentM2"], decline["changePct"]), (1000000, 0, -100))
        missing = report(self.data, self.options, year=2023)["weekComparison"]
        self.assertEqual(missing["status"], "missing_year")
        self.assertIsNone(missing["changePct"])
        boundary = report(self.data, self.options, year=2024, week="2025-W01")["weekComparison"]
        self.assertEqual(boundary["status"], "missing_week")
        self.assertIsNone(boundary["previousM2"])
        undated = report(self.data, self.options, year=2023, week="undated")["weekComparison"]
        self.assertEqual(undated["status"], "undated")

    def test_comparison_can_use_2022_baseline_without_adding_2022_to_year_picker(self):
        rv = self.data["load_monitoring_2_0"]["rv"]
        previous = rv.iloc[0].copy()
        previous["Год ввода по Мосстату"], previous["Дата ввода по Мосстату"], previous["category_жилое"] = 2022, date(2022, 9, 5), 50000
        self.data["load_monitoring_2_0"]["rv"] = pd.concat([rv, previous.to_frame().T], ignore_index=True)
        options = catalog(self.data)
        self.assertNotIn(2022, options["years"])
        c = report(self.data, options, year=2023, week="2023-W36", metric="housing")["weekComparison"]
        self.assertEqual((c["year"], c["previousM2"], c["changePct"]), (2022, 50000, 100))

    def test_year_boundaries_and_leap_day_are_counted_once_in_mosstat_year(self):
        year2023 = periods(2023, date(2023, 12, 31))
        self.assertEqual(year2023[0]["id"], "2022-W52")
        self.assertEqual(year2023[0]["start"], "2023-01-01")
        self.assertEqual(year2023[-1]["end"], "2023-12-31")
        data = report(self.data, self.options, year=2024)
        self.assertEqual(data["weeks"][-1]["id"], "2025-W01")
        self.assertEqual(data["weeks"][-1]["end"], "2024-12-31")
        self.assertEqual(sum(row["weekM2"] for row in data["weeks"]), 3e5)
        leap = next(row for row in data["weeks"] if row["start"] <= "2024-02-29" <= row["end"])
        self.assertEqual(leap["weekM2"], 2e5)
        for before, after in zip(data["weeks"], data["weeks"][1:]):
            self.assertEqual((date.fromisoformat(after["start"]) - date.fromisoformat(before["end"])).days, 1)

    def test_undated_and_wrong_year_dates_are_not_invented_from_permit_or_month(self):
        result = report(self.data, self.options, year=2023)
        reconcile = result["reconciliation"]
        self.assertEqual(reconcile["undatedRecords"], 2)
        self.assertEqual(reconcile["undatedM2"], 230000)
        self.assertEqual(reconcile["registryM2"], reconcile["datedM2"] + reconcile["undatedM2"])
        objects = report(self.data, self.options, year=2023, week="undated", view="objects")
        self.assertEqual(objects["total"], 2)
        self.assertTrue(any(row["date"] is None for row in objects["objects"]))

    def test_annual_control_is_exactly_shared_function_and_gap_is_never_assigned_to_week(self):
        result = report(self.data, self.options, year=2023)
        expected = annual_headline_frame(self.data).set_index("year").loc[2023]
        self.assertAlmostEqual(result["reconciliation"]["annualM2"], sum(expected[c] for c in ("жильё", "МОП", "нежильё", "нежилые_в_жилье")) * 1e6)
        self.assertEqual(result["reconciliation"]["differenceM2"], .5e6)
        self.assertFalse(result["reconciliation"]["balanced"])
        self.assertEqual(result["weeks"][-1]["cumulativeM2"], 1150000)
        objects = report(self.data, self.options, year=2023, view="objects", limit=None)
        self.assertEqual(sum(row["valueM2"] for row in objects["objects"]), result["summary"]["valueM2"])

    def test_current_source_date_truncates_open_week_without_zero_future_weeks(self):
        rv = self.data["load_monitoring_2_0"]["rv"]
        rv["source_file"] = "monitoring_2_0_20240918.xlsx"
        result = report(self.data, self.options, year=2024)
        self.assertEqual(result["cutoff"], "2024-09-18")
        self.assertEqual(result["weeks"][-1]["end"], "2024-09-18")
        self.assertEqual(result["reconciliation"]["undatedM2"], 1e5)
        with self.assertRaises(LookupError):
            report(self.data, self.options, year=2024, week="2024-W51")

    def test_invalid_filters_and_missing_source_never_become_empty_success(self):
        for filters in ({"year": 2022}, {"week": "bad"}, {"metric": "bad"}, {"mode": "bad"}):
            with self.assertRaises(LookupError):
                report(self.data, self.options, **filters)
        with self.assertRaises(ValueError):
            catalog({"load_monitoring_2_0": {"rv": pd.DataFrame()}})

    def test_missing_annual_source_preserves_weekly_data_with_unknown_control(self):
        self.data["load_vvod_static"] = {}
        result = report(self.data, self.options, year=2023)
        self.assertEqual(result["reconciliation"]["registryM2"], 1380000)
        self.assertIsNone(result["reconciliation"]["annualM2"])
        self.assertIsNone(result["reconciliation"]["differenceM2"])

    def test_explicit_zero_areas_are_valid_retained_rows_without_review_warning(self):
        rv = self.data["load_monitoring_2_0"]["rv"]
        zero = rv.iloc[0].copy()
        zero["Дата ввода по Мосстату"] = None
        for column in ("category_жилое", "category_моп", "category_нежилое_в_жилом", "category_нежилое_отдельное"):
            zero[column] = 0
        zero["Общая площадь_measured"] = False
        self.data["load_monitoring_2_0"]["rv"] = pd.DataFrame([zero.copy() for _ in range(29)]).reset_index(drop=True)
        result = report(self.data, self.options, year=2023)
        rec = result["reconciliation"]
        self.assertEqual((rec["registryM2"], rec["undatedM2"], rec["undatedRecords"], rec["undatedAreaRecords"], rec["missingValues"]), (0, 0, 29, 0, 0))
        details = report(self.data, self.options, year=2023, week="undated", view="objects", limit=None)
        self.assertEqual(details["total"], 29)
        self.assertTrue(all(row["valueM2"] == 0 for row in details["objects"]))
        # Opposite nonzero areas are not normal zero rows, even if the net is zero.
        changed = self.data["load_monitoring_2_0"]["rv"]
        changed.loc[0, "category_нежилое_отдельное"] = 1
        changed.loc[1, "category_нежилое_отдельное"] = -1
        rec = report(self.data, self.options, year=2023)["reconciliation"]
        self.assertEqual((rec["undatedM2"], rec["undatedAreaRecords"], rec["missingValues"]), (0, 2, 2))
        changed.loc[2, "category_жилое"] = float("nan")
        self.assertEqual(report(self.data, self.options, year=2023)["reconciliation"]["missingValues"], 3)

    def test_object_pagination_does_not_change_the_selection_or_its_total(self):
        all_rows = report(self.data, self.options, year=2023, view="objects", limit=None)
        first = report(self.data, self.options, year=2023, view="objects", limit=1)
        second = report(self.data, self.options, year=2023, view="objects", offset=1, limit=1)
        self.assertEqual(first["total"], all_rows["total"])
        self.assertEqual(first["objects"] + second["objects"], all_rows["objects"][:2])


class WeeklyApiTests(unittest.TestCase):
    def setUp(self):
        self.data = fixture()
        self.options = catalog(self.data)
        data, options = self.data, self.options
        class Service:
            def catalog(self):
                return {"schemaVersion": 1, "version": "test-version", **options}
            def report(self, **filters):
                try:
                    return {"schemaVersion": 1, "version": "test-version", "source": {"files": ["private-path.xlsx"]}, **report(data, options, **filters)}
                except LookupError as exc:
                    raise FilterUnavailable(str(exc)) from None
        self.service = Service()
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        app = FastAPI()
        def call(func, *args, scope=None):
            try:
                return func(*args)
            except FilterUnavailable as exc:
                raise HTTPException(404, str(exc)) from None
        app.include_router(create_router(None, call, self.service))
        self.store = install_auth(app, AuthSettings(enabled=True, secure_cookie=False, mfa_required=False, database=Path(self.tmp.name) / "auth.sqlite3"))
        for role in ("viewer", "analyst"):
            self.store.set_user(role, "weekly-fixture-password", role)
        self.app = app
        self.base = "/api/v1/commissioning/weekly"

    def test_roles_protect_objects_export_and_keep_aggregate_graph_for_viewer(self):
        self.assertTrue(graph_path(self.base))
        self.assertFalse(graph_path(self.base + "/objects"))
        for role in ("viewer", "analyst"):
            with TestClient(self.app, base_url="http://weekly.test") as client:
                self.assertEqual(client.get(self.base).status_code, 401)
                login = client.post("/api/v1/auth/login", headers={"Origin": "http://weekly.test"}, json={"username": role, "password": "weekly-fixture-password"})
                self.assertEqual(login.status_code, 200)
                options = client.get(self.base + "/catalog")
                self.assertEqual(options.status_code, 200)
                self.assertEqual(options.json()["metrics"], [
                    {"id": "total", "label": "Всего"}, {"id": "housing", "label": "Жильё"}, {"id": "nonresidential", "label": "Нежильё"}])
                result = client.get(self.base, params={"year": 2023, "week": "2023-W36", "metric": "housing"})
                self.assertEqual(result.status_code, 200)
                if role == "viewer":
                    self.assertNotIn("source", result.json())
                self.assertNotIn("objects", result.json())
                for suffix in ("/objects", "/export"):
                    response = client.get(self.base + suffix, params={"required_version": "test-version"})
                    self.assertEqual(response.status_code, 403 if role == "viewer" else 200)
                if role == "analyst":
                    self.assertEqual(client.get(self.base + "/export?required_version=stale").status_code, 409)
                    self.assertEqual(client.get(self.base + "/objects?required_version=test-version&limit=201").status_code, 422)
        projected = viewer_payload(self.base, self.service.report(year=2023))
        self.assertIn("reconciliation", projected)
        self.assertEqual(projected["reconciliation"]["undatedAreaRecords"], 2)
        self.assertEqual(projected["weekComparison"]["status"], "missing_year")
        self.assertNotIn("source", projected)

    def test_export_contains_all_selected_objects_with_exact_scope_and_safe_cells(self):
        self.data["load_monitoring_2_0"]["rv"].loc[0, "Адрес"] = '=HYPERLINK("bad")'
        summary = self.service.report(year=2023, week="2023-W35", metric="housing")
        details = self.service.report(year=2023, week="2023-W35", metric="housing", view="objects", limit=None)
        book = load_workbook(BytesIO(export_workbook(summary, details)), read_only=True)
        self.assertEqual(book.sheetnames, ["Сводка", "Недели", "Объекты"])
        rows = list(book["Объекты"].values)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][9], 1e6)
        self.assertTrue(rows[1][4].startswith("'="))
        book.close()


if __name__ == "__main__":
    unittest.main()
