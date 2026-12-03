"""Dated snapshots stay coherent across imports, map queries and object exports."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from backend.app import create_app
from backend.auth import AuthSettings
from backend.moscow_property_service import MoscowPropertyService
from backend.moscow_property_export import write_export
from backend.profile_service import FilterUnavailable
from backend.viewer_payload import viewer_payload
from docker.moscow_property import select_source, verify_snapshot, RAW_RELATIVE
from pipeline.data_access import DataContext
from pipeline.moscow_property import build, validate, RELATIVE, SEED, WORKBOOK, district_id
from tests.test_moscow_property import fixture

REPO = Path(__file__).resolve().parents[1]
NEW = Path("data/imports/moscow-property-2026-12-01.json")


class PropertyHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "checkout"
        (self.source / SEED).parent.mkdir(parents=True)
        fixture(self.source / WORKBOOK)
        self.old = build(self.source / WORKBOOK)
        (self.source / SEED).write_text(json.dumps(self.old), encoding="utf-8")
        path = self.source / NEW.with_suffix(".xlsx")
        fixture(path)
        book = load_workbook(path)
        del book["Лист2"]
        sheet = book["Сущпол_Москва_112026"]
        sheet.append(["ЦАО", "Арбат", "Новый объект", "Жилой", "01 Жилые", "Дом", 0, 0, 0, 100, 75])
        sheet.append([None, None, None, None, "04 Школы", None, None, None, None, None, None])
        book.save(path)
        book.close()
        self.new = build(path, source_date="2026-12-01", reference=self.old)
        (self.source / NEW).write_text(json.dumps(self.new), encoding="utf-8")

    def publish(self, target="candidate", previous=None):
        root = self.root / target
        declaration = select_source(root, previous, source=self.source, required=True)
        verify_snapshot(root, declaration)
        return root, declaration

    def test_raw_only_uses_current_rows_and_prior_population_with_its_own_date(self):
        self.assertEqual(self.new["sourceDate"], "2026-12-01")
        self.assertEqual(self.new["populationDate"], self.old["populationDate"])
        self.assertEqual(self.new["city"]["population"], self.old["city"]["population"])
        self.assertEqual(self.new["city"]["totalM2"], 1110)
        self.assertEqual(self.new["city"]["records"], 6)
        self.assertEqual(self.new["validation"]["excludedCategoryOnlyRows"], [8])
        self.assertIsNone(self.new["validation"]["maxSheet2DifferenceM2"])
        self.assertIsNone(self.new["source"]["summarySheet"])
        with self.assertRaisesRegex(ValueError, "population reference"):
            build(self.source / NEW.with_suffix(".xlsx"))

    def test_missing_area_on_real_object_is_not_silently_zero_or_dropped(self):
        path = self.source / NEW.with_suffix(".xlsx")
        book = load_workbook(path)
        book.active["J2"] = None
        book.save(path)
        book.close()
        with self.assertRaisesRegex(ValueError, "measurement"):
            build(path, source_date="2026-12-01", reference=self.old)

    def test_publication_installs_latest_and_preserves_old_original_bytes(self):
        root, declaration = self.publish()
        self.assertEqual(declaration["sourceDate"], "2026-12-01")
        history = root / RELATIVE.parent / "history/2026-11-05"
        self.assertEqual((history / "source.xlsx").read_bytes(), (self.source / WORKBOOK).read_bytes())
        self.assertEqual((root / RAW_RELATIVE).read_bytes(), (self.source / NEW.with_suffix(".xlsx")).read_bytes())
        self.assertEqual(len(declaration["history"]), 1)
        previous_bytes = (root / RELATIVE).read_bytes()
        # A future server-side snapshot stays newer than all Git inputs.
        data = json.loads(previous_bytes)
        data["sourceDate"] = "2027-01-01"
        (root / RELATIVE).write_text(json.dumps(data), encoding="utf-8")
        newer, metadata = self.publish("next", previous=root)
        self.assertEqual(metadata["sourceDate"], "2027-01-01")
        self.assertEqual(len(metadata["history"]), 2)
        self.assertEqual(json.loads((root / RELATIVE).read_text())["sourceDate"], "2027-01-01")
        service = MoscowPropertyService(DataContext(newer))
        self.assertEqual([row["sourceDate"] for row in service.report()["snapshots"]], ["2027-01-01", "2026-12-01", "2026-11-05"])

    def test_replacing_current_candidate_preserves_its_old_canonical_before_overwrite(self):
        root = self.root / "candidate"
        (root / RELATIVE).parent.mkdir(parents=True)
        (root / RELATIVE).write_text(json.dumps(self.old), encoding="utf-8")
        (root / RAW_RELATIVE).write_bytes((self.source / WORKBOOK).read_bytes())
        metadata = select_source(root, source=self.source, required=True)
        verify_snapshot(root, metadata)
        self.assertEqual(MoscowPropertyService(DataContext(root)).report(source_date="2026-11-05")["city"]["totalM2"], 1010)

    def test_history_tampering_is_rejected_by_release_verification(self):
        root, metadata = self.publish()
        (root / RELATIVE.parent / "history/2026-11-05/source.xlsx").write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            verify_snapshot(root, metadata)

    def test_service_api_and_viewers_choose_date_and_keep_district_filters(self):
        root, _ = self.publish()
        service = MoscowPropertyService(DataContext(root))
        latest = service.report([district_id("Арбат")])
        old = service.report([district_id("Арбат")], source_date="2026-11-05")
        self.assertEqual(latest["selected"]["totalM2"], 1000)
        self.assertEqual(old["selected"]["totalM2"], 900)
        self.assertEqual(latest["sourceDate"], "2026-12-01")
        projected = viewer_payload("/api/v1/moscow-property", old)
        self.assertEqual(projected["snapshots"], latest["snapshots"])
        self.assertNotIn("source", projected)
        with self.assertRaises(FilterUnavailable):
            service.report(source_date="2020-01-01")
        app = create_app(service=type("Profile", (), {"context": DataContext(root)})(), auth_settings=AuthSettings(enabled=False))
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/v1/moscow-property?source_date=2026-11-05").json()["city"]["totalM2"], 1010)
            self.assertEqual(client.get("/api/v1/moscow-property?source_date=2020-01-01").status_code, 404)
            self.assertEqual(client.get("/api/v1/moscow-property?source_date=../old").status_code, 422)
            response = client.post("/api/v1/moscow-property/export", params={"source_date": "2026-11-05", "required_version": self.new["version"]})
            self.assertEqual(response.status_code, 409)

    def test_exports_pin_the_chosen_date_and_include_only_its_original_objects(self):
        root, _ = self.publish()
        service = MoscowPropertyService(DataContext(root))
        for stamp, expected in (("2026-11-05", 5), ("2026-12-01", 6)):
            report = service.report(source_date=stamp)
            target = self.root / (stamp + ".xlsx")
            self.assertEqual(write_export(service, report, "map", target), expected)
            book = load_workbook(target, read_only=True, data_only=True)
            rows = list(book["Объекты"].values)[1:]
            self.assertEqual(len(rows), expected)
            self.assertAlmostEqual(sum(row[10] for row in rows), report["selected"]["totalM2"])
            book.close()

    def test_supplied_december_snapshot_matches_workbook_and_all_map_territories(self):
        data = validate(json.loads((REPO / NEW).read_text(encoding="utf-8")))
        self.assertEqual(hashlib.sha256((REPO / NEW.with_suffix(".xlsx")).read_bytes()).hexdigest(), data["source"]["sha256"])
        self.assertEqual(data["city"]["records"], 296455)
        self.assertAlmostEqual(data["city"]["totalM2"], 647077086.6481513, places=3)
        self.assertAlmostEqual(data["city"]["housingM2"], 409339317.45171005, places=3)
        self.assertEqual(data["validation"]["excludedCategoryOnlyRows"], [296457])
        geometry = json.loads((REPO / "frontend/public/moscow-property-districts.geojson").read_text(encoding="utf-8"))
        self.assertEqual({row["id"] for row in data["districts"] if row["id"] != "unassigned"}, {row["properties"]["id"] for row in geometry["features"]})


if __name__ == "__main__":
    unittest.main()
