"""Read-only aggregate access; district selection never scans the large workbook."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import threading

from backend.profile_service import FilterUnavailable, SourceUnavailable
from pipeline.data_access import file_signature
from pipeline.moscow_property import RELATIVE, SEED, WORKBOOK, REVISION, GROUPS, ratio, validate, build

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
        self._signature = self._data = None

    def workbook_path(self):
        canonical = self.context.root / RELATIVE
        path = canonical.with_name("source.xlsx")
        if not canonical.is_file() and self.context.root == Path(__file__).resolve().parents[1]:
            path = self.context.root / WORKBOOK
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(self.context.root):
            raise SourceUnavailable("Moscow property original workbook is unavailable")
        return path

    def _load(self):
        path = self.context.root / RELATIVE
        # A development checkout can read its tracked aggregate directly. A
        # published release must contain its own pinned source, never image data.
        if not path.is_file() and self.context.root == Path(__file__).resolve().parents[1]:
            path = self.context.root / SEED
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(self.context.root):
            raise SourceUnavailable("Moscow property source has not been installed")
        with self._lock:
            signature = file_signature(path)
            if signature != self._signature:
                document = validate(json.loads(path.read_text(encoding="utf-8")), allow_legacy=True)
                if not document["version"].startswith(REVISION + "-"):
                    raw = path.with_name("source.xlsx") if path == self.context.root / RELATIVE else self.context.root / WORKBOOK
                    upgraded = build(raw, source_date=document["sourceDate"])
                    if upgraded["source"]["sha256"] != document["source"]["sha256"]:
                        raise SourceUnavailable("Moscow property original workbook differs from its snapshot")
                    document = upgraded
                self._data, self._signature = document, signature
            return self._data

    def report(self, district=None, okrug=None):
        data = self._load()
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
                              "source": data["source"], "validation": data["validation"],
                              "city": {**summary(data["city"]), "categories": data["city"]["categories"]},
                              "districts": [summary(row) for row in data["districts"]],
                              "okrugs": okrugs, "selection": {"districts": sorted(district_ids), "okrugs": sorted(okrug_ids),
                              "districtIds": [row["id"] for row in members]},
                              "selected": {**summary(selected), "categories": selected["categories"]}})
