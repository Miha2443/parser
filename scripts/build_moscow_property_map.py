"""Convert a cached OSM Overpass `out geom` response into district boundaries.

One-off source (not called by daily collection):
https://maps.mail.ru/osm/tools/overpass/api/interpreter
[out:json];area["ISO3166-2"="RU-MOW"]["boundary"="administrative"]->.c;
rel(area.c)["boundary"="administrative"]["admin_level"="8"];out geom;
Boundary data: OpenStreetMap contributors, ODbL 1.0.
"""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.moscow_property import normalized, SEED


def rings(ways):
    pending = list(ways)
    result = []
    while pending:
        ring = list(pending.pop())
        while ring[0] != ring[-1]:
            for i, way in enumerate(pending):
                if ring[-1] == way[0]:
                    ring.extend(way[1:])
                elif ring[-1] == way[-1]:
                    ring.extend(list(reversed(way))[1:])
                elif ring[0] == way[-1]:
                    ring = list(way[:-1]) + ring
                elif ring[0] == way[0]:
                    ring = list(reversed(way))[:-1] + ring
                else:
                    continue
                pending.pop(i)
                break
            else:
                raise ValueError("An OSM boundary ring is not closed")
        if len(ring) < 4:
            raise ValueError("Invalid OSM boundary ring")
        result.append(ring)
    return result


def contains(ring, point):
    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > y) != (y2 > y) and x < (x2-x1)*(y-y1)/(y2-y1)+x1:
            inside = not inside
    return inside


def build(source, report):
    canonical = {normalized(row["name"]): row for row in report["districts"] if row["id"] != "unassigned"}
    features = []
    for relation in source["elements"]:
        if relation["type"] != "relation":
            continue
        name = relation["tags"]["name"]
        key = normalized(re.sub(r"(^район\s+|\s+район$)", "", name, flags=re.I))
        if key not in canonical:
            raise ValueError("OSM district does not match the workbook: " + name)
        outer, inner = [], []
        for member in relation["members"]:
            if member["type"] != "way" or member.get("role") not in {"outer", "inner", ""}:
                continue
            points = [tuple((round(p["lon"], 6), round(p["lat"], 6))) for p in member["geometry"]]
            (inner if member.get("role") == "inner" else outer).append(points)
        polygons = [[ring] for ring in rings(outer)]
        for hole in rings(inner):
            matches = [polygon for polygon in polygons if contains(polygon[0], hole[0])]
            if len(matches) != 1:
                raise ValueError("Ambiguous OSM boundary hole: " + name)
            matches[0].append(hole)
        row = canonical[key]
        features.append({"type": "Feature", "id": row["id"],
                         "properties": {"id": row["id"], "name": row["name"], "osmRelation": relation["id"]},
                         "geometry": {"type": "MultiPolygon", "coordinates": polygons}})
    if {feature["id"] for feature in features} != {row["id"] for row in canonical.values()} or len(features) != len(canonical):
        raise ValueError("The map must cover each named workbook district exactly once")
    return {"type": "FeatureCollection", "attribution": "© OpenStreetMap contributors",
            "license": "https://opendatacommons.org/licenses/odbl/1-0/",
            "source": "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
            "timestamp": source["osm3s"]["timestamp_osm_base"], "features": features}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Cached Overpass JSON, no network requests")
    parser.add_argument("--report", type=Path, default=SEED)
    parser.add_argument("--output", type=Path, default=Path("frontend/public/moscow-property-districts.geojson"))
    args = parser.parse_args()
    result = build(json.loads(args.source.read_text(encoding="utf-8")), json.loads(args.report.read_text(encoding="utf-8")))
    args.output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"Verified {len(result['features'])} district boundaries -> {args.output}")
