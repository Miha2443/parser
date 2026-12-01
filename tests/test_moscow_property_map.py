"""Offline okrug dissolve checks; Shapely is a developer-only generator extra."""
import json
from pathlib import Path
import unittest

try:
    from shapely.geometry import LineString, Point, shape
    from shapely.ops import unary_union
except ImportError:
    shape = None

from scripts.build_moscow_property_okrugs import build

ROOT = Path(__file__).resolve().parents[1]


def rectangle(x, y, width=1, height=1):
    return [[x, y], [x+width, y], [x+width, y+height], [x, y+height], [x, y]]


@unittest.skipIf(shape is None, "Optional map generator dependency: shapely==2.1.2")
class OkrugGeometryTests(unittest.TestCase):
    def test_adjacent_districts_are_dissolved_but_islands_and_holes_stay(self):
        features = [
            {"properties": {"id": "a"}, "geometry": {"type": "MultiPolygon", "coordinates": [[rectangle(0, 0)], [rectangle(3, 3), rectangle(3.2, 3.2, .2, .2)]]}},
            {"properties": {"id": "b"}, "geometry": {"type": "MultiPolygon", "coordinates": [[rectangle(1, 0)]]}},
            {"properties": {"id": "c"}, "geometry": {"type": "MultiPolygon", "coordinates": [[rectangle(10, 0)]]}},
        ]
        data = {"type": "FeatureCollection", "attribution": "OSM", "license": "ODbL", "source": "local", "timestamp": "2026-12-01", "features": features}
        report = {"districts": [{"id": key, "name": key, "okrugs": ["A" if key in {"a", "b"} else "B"]} for key in ("a", "b", "c")]}
        result = build(data, report)
        self.assertEqual(len(result["features"]), 2)
        joined = shape(result["features"][0]["geometry"])
        self.assertTrue(joined.is_valid)
        self.assertEqual(len(joined.geoms), 2)
        self.assertEqual(joined.boundary.intersection(LineString([(1, .2), (1, .8)])).length, 0)
        self.assertFalse(joined.covers(Point(3.3, 3.3)))
        self.assertTrue(joined.covers(Point(3.8, 3.8)))
        self.assertEqual(result["features"][0]["properties"]["districtIds"], ["a", "b"])
        report["districts"][0]["okrugs"] = ["A", "B"]
        with self.assertRaisesRegex(ValueError, "one verified okrug"):
            build(data, report)

    def test_checked_in_map_has_exactly_12_valid_unions_without_internal_edges(self):
        districts = json.loads((ROOT / "frontend/public/moscow-property-districts.geojson").read_text(encoding="utf-8"))
        report = json.loads((ROOT / "data/imports/moscow-property-2026-11-05.json").read_text(encoding="utf-8"))
        expected = build(districts, report)
        actual = json.loads((ROOT / "frontend/public/moscow-property-okrugs.geojson").read_text(encoding="utf-8"))
        self.assertEqual(actual, json.loads(json.dumps(expected)))
        self.assertEqual(len(actual["features"]), 12)
        source = {feature["properties"]["id"]: shape(feature["geometry"]) for feature in districts["features"]}
        covered = []
        for feature in actual["features"]:
            geometry = shape(feature["geometry"])
            members = feature["properties"]["districtIds"]
            covered.extend(members)
            parts = [source[key] for key in members]
            self.assertTrue(geometry.is_valid)
            self.assertEqual(geometry.geom_type, "MultiPolygon")
            self.assertLess(geometry.symmetric_difference(unary_union(parts)).area, 1e-12)
            self.assertLess(geometry.boundary.length, sum(part.boundary.length for part in parts))
        self.assertEqual(len(covered), 132)
        self.assertEqual(set(covered), set(source))


if __name__ == "__main__":
    unittest.main()
