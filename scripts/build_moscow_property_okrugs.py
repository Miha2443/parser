"""Dissolve the local district map into one multipart feature per okrug.

Developer-only generator: pip install shapely==2.1.2. The dashboard and server
read the checked-in GeoJSON and do not require Shapely or network access.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.moscow_property import SEED


def build(district_map, report):
    from shapely.geometry import MultiPolygon, mapping, shape
    from shapely.ops import unary_union

    districts = {row["id"]: row for row in report["districts"] if row["id"] != "unassigned"}
    features = district_map["features"]
    if len(features) != len(districts) or {feature["properties"]["id"] for feature in features} != set(districts):
        raise ValueError("District geometry must exactly cover the workbook")
    groups = {}
    for feature in features:
        row = districts[feature["properties"]["id"]]
        if len(row["okrugs"]) != 1:
            raise ValueError("An okrug boundary needs one verified okrug per district: " + row["name"])
        geometry = shape(feature["geometry"])
        if geometry.is_empty or not geometry.is_valid:
            raise ValueError("Invalid source district geometry: " + row["name"])
        groups.setdefault(row["okrugs"][0], []).append((row["id"], geometry))
    dissolved = []
    for code, members in sorted(groups.items()):
        geometry = unary_union([geometry for _, geometry in members])
        if geometry.geom_type == "Polygon":
            geometry = MultiPolygon([geometry])
        if geometry.geom_type != "MultiPolygon" or geometry.is_empty or not geometry.is_valid:
            raise ValueError("Invalid dissolved okrug geometry: " + code)
        # Dissolve preserves all islands and holes; no bounding hull, buffering,
        # simplification, gap filling or coordinate redistribution is applied.
        if any(part.difference(geometry).area > 1e-12 for _, part in members):
            raise ValueError("An okrug lost part of a district: " + code)
        dissolved.append({"type": "Feature", "id": code,
                          "properties": {"id": code, "name": code, "districtIds": sorted(identifier for identifier, _ in members)},
                          "geometry": mapping(geometry)})
    canonical = json.dumps(district_map, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"type": "FeatureCollection", "attribution": district_map["attribution"],
            "license": district_map["license"], "source": district_map["source"], "timestamp": district_map["timestamp"],
            "method": "union_of_districts_by_okrug", "districtMapSha256": hashlib.sha256(canonical).hexdigest(),
            "features": dissolved}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--districts", type=Path, default=Path("frontend/public/moscow-property-districts.geojson"))
    parser.add_argument("--report", type=Path, default=SEED)
    parser.add_argument("--output", type=Path, default=Path("frontend/public/moscow-property-okrugs.geojson"))
    args = parser.parse_args()
    data = build(json.loads(args.districts.read_text(encoding="utf-8")), json.loads(args.report.read_text(encoding="utf-8")))
    args.output.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"Dissolved district boundaries -> {len(data['features'])} okrugs: {args.output}")
