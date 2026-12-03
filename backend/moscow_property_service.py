"""Read-only aggregate access; district selection never scans the large workbook."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import threading

from backend.profile_service import FilterUnavailable, SourceUnavailable
from pipeline.data_access import file_signature
from pipeline.moscow_property import RELATIVE, REVISION, GROUPS, ratio, validate, build, snapshot_paths

OKRUG_NAMES = {"ЦАО": "Центральный", "САО": "Северный", "СВАО": "Северо-Восточный", "ВАО": "Восточный",
               "ЮВАО": "Юго-Восточный", "ЮАО": "Южный", "ЮЗАО": "Юго-Западный", "ЗАО": "Западный",
               "СЗАО": "Северо-Западный", "ЗелАО": "Зеленоградский", "НАО": "Новомосковский", "ТАО": "Троицкий"}


def summary(row):
    return {key: value for key, value in row.items() if key not in {"categories", "types", "focus"}}


def aggregate(rows, identifier, name):
    """Sum the union of districts once, then calculate weighted shares."""
    fields = ("totalM2", "housingM2", "nonresidentialM2", "housingLivingM2", "housingNonlivingM2", "dachasM2", "records")
    result = {key: sum(row[key] for row in rows) for key in fields}
    population = sum(row["population"] for row in rows) if all(row["population"] is not None for row in rows) else None
    result.update(id=identifier, name=name, population=population, okrugs=sorted({o for row in rows for o in row["okrugs"]}),
                  housingPercent=ratio(result["housingM2"], result["totalM2"]),
                  nonresidentialPercent=ratio(result["nonresidentialM2"], result["totalM2"]),
                  nonresidentialPerPersonM2=result["nonresidentialM2"] / population if population else None)
    categories = {}
    for row in rows:
        for item in row["categories"]:
            target = categories.setdefault(item["id"], {**item, "areaM2": 0, "records": 0})
            for key in ("areaM2", "records"):
                target[key] += item[key]
    result["categories"] = [categories[key] for key in sorted(categories)]
    result["groups"] = []
    for key, (label, _) in GROUPS.items():
        items = [group for row in rows for group in row["groups"] if group["id"] == key]
        area = sum(item["areaM2"] for item in items)
        result["groups"].append({"id": key, "label": label, "areaM2": area, "records": sum(item["records"] for item in items),
                                 "sharePercent": ratio(area, result["nonresidentialM2"]), "perPersonM2": area / population if population else None})
    return result


class MoscowPropertyService:
    def __init__(self, context):
        self.context = context
        self._lock = threading.Lock()
        self._cache = {}

    def workbook_path(self, source_date=None):
        catalog = self._catalog()
        selected = self._choose(catalog, source_date)
        path = selected["raw"]
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(self.context.root):
            raise SourceUnavailable("Moscow property original workbook is unavailable")
        return path

    def _catalog(self):
        # A development checkout can read its tracked aggregate directly. A
        # published release must contain its own pinned source, never image data.
        seeds = not (self.context.root / RELATIVE).is_file() and self.context.root == Path(__file__).resolve().parents[1]
        locations = list(snapshot_paths(self.context.root, seeds=seeds))
        if not locations:
            raise SourceUnavailable("Moscow property source has not been installed")
        with self._lock:
            catalog = {}
            for path, raw, expected_date in locations:
                if path.is_symlink() or not path.resolve().is_relative_to(self.context.root):
                    raise SourceUnavailable("Unsafe Moscow property snapshot path")
                signature = file_signature(path)
                cached = self._cache.get(path)
                if not cached or signature != cached[0]:
                    document = validate(json.loads(path.read_text(encoding="utf-8")), allow_legacy=True)
                    if not document["version"].startswith(REVISION + "-"):
                        upgraded = build(raw, source_date=document["sourceDate"])
                        if upgraded["source"]["sha256"] != document["source"]["sha256"]:
                            raise SourceUnavailable("Moscow property original workbook differs from its snapshot")
                        document = upgraded
                    self._cache[path] = signature, document
                document = self._cache[path][1]
                if expected_date and document["sourceDate"] != expected_date:
                    raise SourceUnavailable("Moscow property snapshot date does not match its directory")
                catalog.setdefault(document["sourceDate"], {"data": document, "raw": raw})
            return catalog

    @staticmethod
    def _choose(catalog, source_date):
        selected = source_date or max(catalog)
        if selected not in catalog:
            raise FilterUnavailable("Unknown Moscow property snapshot date")
        return catalog[selected]

    def _load(self, source_date=None):
        return self._choose(self._catalog(), source_date)["data"]

    def report(self, district=None, okrug=None, source_date=None):
        catalog = self._catalog()
        data = self._choose(catalog, source_date)["data"]
        requested = lambda value: [value] if isinstance(value, str) else list(value or [])
        district_ids, okrug_ids = set(requested(district)), set(requested(okrug))
        if district_ids == {"city"}:
            district_ids.clear()
        lookup = {row["id"]: row for row in data["districts"]}
        okrugs = []
        for code in sorted({o for row in data["districts"] for o in row["okrugs"]}):
            members = [row for row in data["districts"] if code in row["okrugs"]]
            okrugs.append({**summary(aggregate(members, code, code)), "label": OKRUG_NAMES.get(code, code),
                           "districtIds": [row["id"] for row in members]})
        if not district_ids <= lookup.keys() or not okrug_ids <= {row["id"] for row in okrugs}:
            raise FilterUnavailable("Unknown Moscow property district or okrug")
        chosen = district_ids | {row["id"] for row in data["districts"] if okrug_ids & set(row["okrugs"])}
        members = [row for row in data["districts"] if row["id"] in chosen]
        if not chosen:
            selected = data["city"]
        elif len(members) == 1:
            selected = members[0]
        else:
            labels = [*sorted(okrug_ids), *[row["name"] for row in members if row["id"] in district_ids and not okrug_ids & set(row["okrugs"])]]
            selected = aggregate(members, "selection", ", ".join(labels))
        return copy.deepcopy({"schemaVersion": 1, "version": data["version"],
                              "sourceDate": data["sourceDate"], "populationDate": data["populationDate"],
                              "snapshots": [{"sourceDate": key, "version": catalog[key]["data"]["version"]} for key in sorted(catalog, reverse=True)],
                              "source": data["source"], "validation": data["validation"],
                              "city": {**summary(data["city"]), "categories": data["city"]["categories"]},
                              "districts": [summary(row) for row in data["districts"]],
                              "okrugs": okrugs, "selection": {"districts": sorted(district_ids), "okrugs": sorted(okrug_ids),
                              "districtIds": [row["id"] for row in members]},
                              "selected": {**summary(selected), "categories": selected["categories"]}})
