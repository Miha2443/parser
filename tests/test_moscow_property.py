"""Accounting, district matching, immutable publication and viewer contracts."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from backend.app import create_app
from backend.auth import AuthSettings, graph_path
from backend.moscow_property_service import MoscowPropertyService
from backend.profile_service import FilterUnavailable, SourceUnavailable
from backend.viewer_payload import viewer_payload
from docker import publication
from docker.moscow_property import select_source, verify_snapshot, RAW_RELATIVE
from pipeline.data_access import DataContext
from pipeline.moscow_property import build, validate, RELATIVE, SEED, WORKBOOK, district_id

REPO = Path(__file__).resolve().parents[1]


def fixture(path):
    book = Workbook()
    ready = book.active
    ready.title = "Лист2"
    ready.append(["Район", *([None] * 46)])
    for name, total, housing, population, social in (("Хорошево-Мневники", 100, 20, 100, 80), ("Арбат", 900, 900, 900, 0), ("(пусто)", 10, 10, None, 0)):
        ready.append([name, total, housing, total-housing, population, None, social, 0, 0])
    raw = book.create_sheet("Сущпол_Москва_112026")
    raw.append(["Округ", "Район", "Адрес", "Класс", "ФНО", "Тип", "СПП", "СППЖ", "СППН", "Общая площадь", "Квартиры"])
    for name, category, typ, area in (("Хорошёво-Мневники", "Дачи", "Дача", 20), ("Хорошёво-Мневники", "06 Лечебно-оздоровительные ", "Поликлиника", 30), ("Хорошёво-Мневники", "06 Лечебно-оздоровительные", "Больница", 50), ("Арбат", "01 Жилые", "Дом", 900), (None, "01 Жилые", "Дом", 10)):
        raw.append(["Округ", name, "Один адрес", "Нежилой", category, typ, 999999, 88888, 77777, area, 123456])
    book.save(path)
    book.close()


class AccountingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / "input.xlsx"
        fixture(self.path)

    def test_column_j_dachas_normalized_districts_and_weighted_city_shares(self):
        data = build(self.path)
        self.assertEqual(data["city"]["totalM2"], 1010)
        self.assertEqual(data["city"]["housingM2"], 930)
        self.assertAlmostEqual(data["city"]["nonresidentialPercent"], 80 / 1010 * 100)
        self.assertAlmostEqual(data["city"]["nonresidentialPerPersonM2"], .08)
        district = next(row for row in data["districts"] if row["name"] == "Хорошево-Мневники")
        self.assertEqual(district["housingM2"], 20)
        self.assertEqual(district["categories"][0]["areaM2"], 80)
        self.assertEqual(district["focus"][2]["areaM2"], 30)
        self.assertEqual(district["focus"][2]["records"], 1)
        self.assertEqual(data["districts"][-1]["id"], "unassigned")
        self.assertEqual(data["city"]["records"], 5)

    def test_failed_sheet2_reconciliation_does_not_produce_a_snapshot(self):
        book = load_workbook(self.path)
        book["Лист2"]["B2"] = 101
        book.save(self.path)
        with self.assertRaisesRegex(ValueError, "reconciliation"):
            build(self.path)

    def test_negative_missing_and_unknown_values_fail_closed(self):
        for column, value in ((10, -1), (10, None), (5, "99 Неизвестно"), (2, "Несуществующий район")):
            with self.subTest(column=column, value=value):
                fixture(self.path)
                book = load_workbook(self.path)
                book["Сущпол_Москва_112026"].cell(2, column).value = value
                book.save(self.path)
                with self.assertRaises(ValueError):
                    build(self.path)

    def test_service_selection_is_explicit_and_never_uses_another_root(self):
        service = MoscowPropertyService(DataContext(self.root))
        with self.assertRaises(SourceUnavailable):
            service.report()
        path = self.root / RELATIVE
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(build(self.path)), encoding="utf-8")
        self.assertEqual(service.report(district_id("Арбат"))["selected"]["totalM2"], 900)
        with self.assertRaises(FilterUnavailable):
            service.report("invented")
        with TestClient(create_app(service=type("Profile", (), {"context": DataContext(self.root)})(), auth_settings=AuthSettings(enabled=False))) as client:
            self.assertEqual(client.get("/api/v1/moscow-property").status_code, 200)
            self.assertEqual(client.get("/api/v1/moscow-property?district=invented").status_code, 404)

    def test_viewers_receive_aggregates_without_source_paths(self):
        path = self.root / RELATIVE
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(build(self.path)), encoding="utf-8")
        report = MoscowPropertyService(DataContext(self.root)).report()
        projected = viewer_payload("/api/v1/moscow-property", report)
        self.assertTrue(graph_path("/api/v1/moscow-property"))
        self.assertFalse(graph_path("/api/v1/moscow-property/export"))
        self.assertNotIn("source", projected)
        self.assertNotIn("validation", projected)
        self.assertEqual(projected["city"]["totalM2"], 1010)
        self.assertEqual(projected["selected"]["types"], report["selected"]["types"])


class SuppliedSnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((REPO / SEED).read_text(encoding="utf-8"))

    def test_source_checksum_and_accounting(self):
        self.assertEqual(hashlib.sha256((REPO / WORKBOOK).read_bytes()).hexdigest(), self.data["source"]["sha256"])
        validate(self.data)
        self.assertEqual(self.data["city"]["records"], 294980)
        self.assertEqual(len(self.data["districts"]), 133)
        self.assertAlmostEqual(self.data["city"]["housingM2"], 411297362.6176, places=3)
        self.assertAlmostEqual(self.data["city"]["nonresidentialM2"], 233442969.14354, places=3)
        self.assertLess(self.data["validation"]["maxSheet2DifferenceM2"], .01)

    def test_map_covers_all_named_districts_including_current_tinao(self):
        geometry = json.loads((REPO / "frontend/public/moscow-property-districts.geojson").read_text(encoding="utf-8"))
        expected = {row["id"] for row in self.data["districts"] if row["id"] != "unassigned"}
        self.assertEqual({row["properties"]["id"] for row in geometry["features"]}, expected)
        self.assertEqual(len(geometry["features"]), 132)
        self.assertEqual(len({row["properties"]["osmRelation"] for row in geometry["features"]}), 132)
        for feature in geometry["features"]:
            for polygon in feature["geometry"]["coordinates"]:
                for ring in polygon:
                    self.assertGreaterEqual(len(ring), 4)
                    self.assertEqual(ring[0], ring[-1])


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.work = self.root / "work"
        (self.work / WORKBOOK).parent.mkdir(parents=True)
        fixture(self.work / WORKBOOK)
        (self.work / SEED).write_text(json.dumps(build(self.work / WORKBOOK)), encoding="utf-8")

    def test_import_checksum_and_previous_newer_source(self):
        current = self.root / "candidate"
        declaration = select_source(current, source=self.work, required=True)
        verify_snapshot(current, declaration)
        self.assertEqual(declaration["selection"], "seed")
        (current / RAW_RELATIVE).write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            verify_snapshot(current, declaration)
        with self.assertRaises(ValueError):
            (self.work / WORKBOOK).write_bytes(b"corrupt")
            select_source(self.root / "invalid", source=self.work, required=True)

    def test_newer_published_workbook_survives_old_git_seed(self):
        previous = self.root / "previous"
        select_source(previous, source=self.work, required=True)
        data = json.loads((previous / RELATIVE).read_text(encoding="utf-8"))
        data["sourceDate"] = "2026-12-01"
        (previous / RELATIVE).write_text(json.dumps(data), encoding="utf-8")
        candidate = self.root / "candidate"
        declaration = select_source(candidate, previous, source=self.work)
        self.assertEqual(declaration["selection"], "previous")
        self.assertEqual(declaration["sourceDate"], "2026-12-01")
        verify_snapshot(candidate, declaration)

    def test_static_publication_uses_live_data_and_never_collects_or_rebuilds(self):
        runtime = self.root / "runtime"
        previous = runtime / "releases/good"
        (previous / "data/processed").mkdir(parents=True)
        (previous / "downloads").mkdir()
        (previous / "downloads/verified.xls").write_bytes(b"served download")
        (self.work / "downloads").mkdir()
        (self.work / "downloads/verified.xls").write_bytes(b"stale working download")
        declaration = {"schema_version": 2, "status": "degraded", "full_marts_built": True,
                       "sources": {}, "optional_sources": {}, "run_id": "last-run", "supplemental_sources": {}}
        (previous / "data/processed/publication_status.json").write_text(json.dumps(declaration), encoding="utf-8")
        with patch.object(publication, "live_target", return_value="releases/good"), patch.object(publication, "swap"), \
             patch("pipeline.construction_tree_history.prepare"), patch("pipeline.construction_tree_history.stage"), \
             patch.object(publication, "build_candidate") as rebuild, patch.object(publication, "build_candidate_processed") as processed, \
             patch.object(publication, "validate") as proof, patch.object(publication.subprocess, "run") as collector:
            publication.publish(self.work, runtime, static_import=True)
        rebuild.assert_not_called()
        processed.assert_not_called()
        collector.assert_not_called()
        proof.assert_called_once()
        next_release = runtime / json.loads((runtime / "pending.json").read_text())["next"]
        self.assertEqual((next_release / "downloads/verified.xls").read_bytes(), b"served download")
        self.assertEqual((previous / "downloads/verified.xls").read_bytes(), b"served download")
        updated = json.loads((next_release / "data/processed/publication_status.json").read_text())
        self.assertEqual(updated["run_id"], "last-run")
        self.assertEqual(updated["status"], "degraded")
        verify_snapshot(next_release, updated["supplemental_sources"]["moscow_property"])


if __name__ == "__main__":
    unittest.main()
