"""Existing Moscow property stock: a reproducible aggregate of the supplied workbook.

Areas use column J, not gross floor area (G) or apartment area (K). The source's
Sheet2 includes dachas in housing; the dashboard classifies them as nonhousing.
Column K splits the area of residential objects. No record is treated as a unique
building: the workbook has neither an object identifier nor a cadastral number.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
import hashlib
import json
import math
from pathlib import Path
import re

REVISION = "moscow-stock-v2"
RELATIVE = Path("data/raw/realty/moscow_property/stock.json")
SEED = Path("data/imports/moscow-property-2026-11-05.json")
WORKBOOK = Path("data/imports/moscow-property-2026-11-05.xlsx")
GROUPS = {
    "social": ("СОЦ-БЫТ", {"02", "03", "04", "05", "06", "07", "08", "09", "10", "11", "22"}),
    "mpt": ("МПТ", {"13", "14"}),
    "utilities": ("ЖКХ", {"12", "15", "16", "17", "19", "20"}),
}
NUMBERS = ("totalM2", "housingM2", "nonresidentialM2", "dachasM2", "records", "population")
FOCUS = (("shops", "Магазины", "Магазин"), ("schools", "Школы", "Школа"),
         ("clinics", "Поликлиники", "Поликлиника"))


def snapshot_paths(root, *, seeds=False):
    """Only dated local snapshots; never look outside the release for history."""
    root = Path(root)
    if seeds:
        for path in sorted((root / SEED.parent).glob("moscow-property-*.json")):
            match = re.fullmatch(r"moscow-property-(\d{4}-\d{2}-\d{2})\.json", path.name)
            if match:
                yield path, path.with_suffix(".xlsx"), match[1]
    else:
        path = root / RELATIVE
        if path.is_file():
            yield path, path.with_name("source.xlsx"), None
        for path in sorted((root / RELATIVE.parent / "history").glob("*/stock.json")):
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", path.parent.name):
                yield path, path.with_name("source.xlsx"), path.parent.name


def normalized(value):
    return " ".join(str(value or "").replace("ё", "е").replace("Ё", "Е").split()).casefold()


def district_id(name):
    return "district-" + hashlib.sha256(normalized(name).encode()).hexdigest()[:12]


def ratio(part, whole):
    return part / whole * 100 if whole else None


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"Invalid nonnegative property measurement: {value!r}")
    return value


def placeholder_row(row):
    """A trailing category-only template line is not an object record."""
    return bool(row[4]) and all(value is None for i, value in enumerate(row) if i != 4)


def _summarize(name, categories, types, population, okrugs, living=0):
    cats = [{"id": key, "label": value[0], "areaM2": value[1], "records": value[2],
             "group": "housing" if key == "01" else "other" if key == "dachas" else next(g for g, (_, ids) in GROUPS.items() if key in ids)}
            for key, value in sorted(categories.items())]
    rows = [{"label": key, "areaM2": value[0], "records": value[1]} for key, value in sorted(types.items())]
    total = sum(row["areaM2"] for row in cats)
    housing = sum(row["areaM2"] for row in cats if row["group"] == "housing")
    nonres = total - housing
    return {"id": "city" if name == "Москва" else "unassigned" if name == "Без района" else district_id(name),
            "name": name, "okrugs": sorted(okrugs), "totalM2": total, "housingM2": housing,
            "nonresidentialM2": nonres, "dachasM2": sum(row["areaM2"] for row in cats if row["id"] == "dachas"),
            "housingLivingM2": living, "housingNonlivingM2": housing - living,
            "housingPercent": ratio(housing, total), "nonresidentialPercent": ratio(nonres, total),
            "records": sum(row["records"] for row in cats), "population": population,
            "nonresidentialPerPersonM2": nonres / population if population else None,
            "groups": [{"id": key, "label": label,
                        "areaM2": sum(row["areaM2"] for row in cats if row["group"] == key),
                        "records": sum(row["records"] for row in cats if row["group"] == key),
                        "sharePercent": ratio(sum(row["areaM2"] for row in cats if row["group"] == key), nonres),
                        "perPersonM2": sum(row["areaM2"] for row in cats if row["group"] == key) / population if population else None}
                       for key, (label, _) in GROUPS.items()],
            "focus": [{"id": key, "label": label, "type": typ,
                       "areaM2": types.get(typ, (0, 0))[0], "records": types.get(typ, (0, 0))[1]}
                      for key, label, typ in FOCUS], "categories": cats, "types": rows}


def build(workbook, *, source_date="2026-11-05", reference=None):
    """Stream object rows; reconcile Sheet2 or retain a dated population reference."""
    import openpyxl
    workbook = Path(workbook)
    date.fromisoformat(source_date)
    book = openpyxl.load_workbook(workbook, read_only=True, data_only=True)
    try:
        source_sheets = [name for name in book.sheetnames if name.startswith("Сущпол_Москва")]
        has_summary = "Лист2" in book.sheetnames
        if len(source_sheets) != 1 or not has_summary and reference is None:
            raise ValueError("Expected one Moscow raw sheet and Sheet2 or a population reference")
        sheet2 = {}
        if not has_summary:
            reference = validate(reference)
            for item in reference["districts"]:
                sheet2[item["name"]] = [item["name"], None, None, None, item["population"]]
        for row in book["Лист2"].iter_rows(min_row=2, values_only=True) if has_summary else []:
            if not row[0]:
                continue
            name = "Без района" if row[0] == "(пусто)" else str(row[0]).strip()
            if name in sheet2:
                raise ValueError("Duplicate Sheet2 district: " + name)
            sheet2[name] = row
        categories, types, okrugs, living = {}, {}, {}, defaultdict(float)
        excluded_rows = []
        canonical = {normalized(name): name for name in sheet2}
        if len(canonical) != len(sheet2):
            raise ValueError("Ambiguous normalized district names")
        for name in ["Москва", *sheet2]:
            categories[name], types[name], okrugs[name] = {}, defaultdict(lambda: [0.0, 0]), set()
        raw_sheet = book[source_sheets[0]]
        headers = next(raw_sheet.values)
        if "Общая площадь" not in str(headers[9]) or "Район" not in str(headers[1]):
            raise ValueError("Unexpected raw stock columns")
        for index, row in enumerate(raw_sheet.iter_rows(min_row=2, values_only=True), 2):
            if all(value is None for value in row):
                continue
            if placeholder_row(row):
                excluded_rows.append(index)
                continue
            raw_name = str(row[1]).strip() if row[1] else "Без района"
            name = canonical.get(normalized(raw_name))
            if name is None:
                raise ValueError(f"Raw district absent from Sheet2 at row {index}: {raw_name}")
            label = " ".join(str(row[4] or "").split())
            match = re.match(r"^(\d{2})\s+", label)
            key = "dachas" if label == "Дачи" else match[1] if match else None
            if key != "01" and key != "dachas" and not any(key in ids for _, ids in GROUPS.values()):
                raise ValueError(f"Unknown functional category at row {index}: {label}")
            area = _number(row[9])
            apartment_area = _number(row[10]) if key == "01" else 0
            # Six source records differ by 0.02–0.04 m² due to source rounding.
            # Preserve their literal values; never clamp or redistribute areas.
            if key == "01" and apartment_area > area + 0.05:
                raise ValueError(f"Apartment area exceeds residential object area at row {index}")
            typ = " ".join(str(row[5] or "Тип не указан").split())
            for target in ("Москва", name):
                cat = categories[target].setdefault(key, [label, 0.0, 0])
                cat[1] += area
                cat[2] += 1
                types[target][typ][0] += area
                types[target][typ][1] += 1
                living[target] += apartment_area
                if row[0]:
                    okrugs[target].add(str(row[0]).strip())
        districts = []
        deviations = []
        for name, row in sheet2.items():
            population = _number(row[4]) if row[4] is not None else None
            item = _summarize(name, categories[name], types[name], population, okrugs[name], living[name])
            if not has_summary:
                districts.append(item)
                continue
            # Reconcile the original Sheet2 convention before reclassification.
            actual = [item["totalM2"], item["housingM2"] + item["dachasM2"], item["nonresidentialM2"] - item["dachasM2"]]
            actual += [g["areaM2"] for g in item["groups"]]
            for column, value in zip((1, 2, 3, 6, 7, 8), actual):
                expected = _number(row[column])
                diff = abs(value - expected)
                deviations.append(diff)
                if diff > 0.01:
                    raise ValueError(f"Sheet2 reconciliation failed: {name}, column {column+1}, {value} != {expected}")
            districts.append(item)
        city = _summarize("Москва", categories["Москва"], types["Москва"],
                          sum(item["population"] or 0 for item in districts), okrugs["Москва"], living["Москва"])
        sha = hashlib.sha256(workbook.read_bytes()).hexdigest()
        result = {"schemaVersion": 1, "version": f"{REVISION}-{sha[:16]}", "sourceDate": source_date,
                  "populationDate": "2025-01-01" if has_summary else reference["populationDate"], "source": {"file": workbook.name, "sha256": sha,
                  "rawSheet": source_sheets[0], "summarySheet": "Лист2" if has_summary else None, "areaColumn": "J"},
                  "validation": {"rawRows": city["records"], "districts": len(sheet2)-("Без района" in sheet2),
                                 "maxSheet2DifferenceM2": max(deviations) if deviations else None, "toleranceM2": 0.01,
                                 "excludedCategoryOnlyRows": excluded_rows,
                                 "populationReferenceDate": reference["sourceDate"] if not has_summary else None},
                  "city": city, "districts": districts}
        validate(result)
        return result
    finally:
        book.close()


def validate(document, *, allow_legacy=False):
    """Structural and accounting checks also run before publishing a static seed."""
    revision = "moscow-stock-v1" if allow_legacy and str(document.get("version", "")).startswith("moscow-stock-v1-") else REVISION
    legacy = revision != REVISION
    if document.get("schemaVersion") != 1 or not str(document.get("version", "")).startswith(revision + "-"):
        raise ValueError("Unsupported Moscow property snapshot")
    date.fromisoformat(document["sourceDate"])
    date.fromisoformat(document["populationDate"])
    source = document["source"]
    if not re.fullmatch(r"[a-f0-9]{64}", source["sha256"]):
        raise ValueError("Missing workbook checksum")
    if document["version"] != f"{revision}-{source['sha256'][:16]}":
        raise ValueError("Property version does not match the workbook")
    districts = document["districts"]
    if not districts or len({row["id"] for row in districts}) != len(districts):
        raise ValueError("Missing or duplicate property districts")
    close = lambda a, b: math.isclose(a, b, rel_tol=1e-10, abs_tol=0.01)
    for row in [document["city"], *districts]:
        for key in NUMBERS:
            if key != "population" or row[key] is not None:
                _number(row[key])
        if not isinstance(row["records"], int) or row["population"] is not None and not isinstance(row["population"], int):
            raise ValueError("Noninteger property record/population count")
        for field in ("groups", "categories", "types", "focus"):
            for item in row[field]:
                _number(item["areaM2"])
                _number(item["records"])
                if not isinstance(item["records"], int):
                    raise ValueError("Noninteger property record count")
        if len(row["groups"]) != 3 or {group["id"] for group in row["groups"]} != set(GROUPS):
            raise ValueError("Property groups are incomplete")
        if len({item["id"] for item in row["categories"]}) != len(row["categories"]):
            raise ValueError("Duplicate functional category")
        if len({item["label"] for item in row["types"]}) != len(row["types"]):
            raise ValueError("Duplicate property type")
        if not close(row["housingM2"] + row["nonresidentialM2"], row["totalM2"]):
            raise ValueError("Property housing/nonhousing balance mismatch")
        if not close(sum(g["areaM2"] for g in row["groups"]) + (0 if legacy else row["dachasM2"]), row["nonresidentialM2"]):
            raise ValueError("Property functional group balance mismatch")
        if not legacy:
            if not close(_number(row["housingLivingM2"]) + _number(row["housingNonlivingM2"]), row["housingM2"]):
                raise ValueError("Residential object area split mismatch")
            if not close(row["housingM2"], sum(c["areaM2"] for c in row["categories"] if c["id"] == "01")):
                raise ValueError("Residential objects must contain only FNO 01")
        if not close(sum(g["areaM2"] for g in row["categories"]), row["totalM2"]):
            raise ValueError("Property category balance mismatch")
        if not close(sum(g["areaM2"] for g in row["types"]), row["totalM2"]):
            raise ValueError("Property type balance mismatch")
        if row["records"] != sum(g["records"] for g in row["categories"]):
            raise ValueError("Property record count mismatch")
        if row["records"] != sum(g["records"] for g in row["types"]):
            raise ValueError("Property type record count mismatch")
        for key, actual in (("housingPercent", ratio(row["housingM2"], row["totalM2"])),
                            ("nonresidentialPercent", ratio(row["nonresidentialM2"], row["totalM2"]))):
            if actual is None and row[key] is not None or actual is not None and not close(_number(row[key]), actual):
                raise ValueError("Property share mismatch")
        for group in row["groups"]:
            if not close(group["areaM2"], sum(item["areaM2"] for item in row["categories"] if item["group"] == group["id"])):
                raise ValueError("Property group/category mismatch")
            expected_share = ratio(group["areaM2"], row["nonresidentialM2"])
            expected_per_person = group["areaM2"] / row["population"] if row["population"] else None
            for actual, expected in ((group["sharePercent"], expected_share), (group["perPersonM2"], expected_per_person),
                                     (row["nonresidentialPerPersonM2"], row["nonresidentialM2"] / row["population"] if row["population"] else None)):
                if expected is None and actual is not None or expected is not None and not close(_number(actual), expected):
                    raise ValueError("Property share/per-person mismatch")
        if {item["id"] for item in row["focus"]} != {item[0] for item in FOCUS} or len(row["focus"]) != len(FOCUS):
            raise ValueError("Property focus categories are incomplete")
        types = {item["label"]: item for item in row["types"]}
        for item, (identifier, _, typ) in zip(row["focus"], FOCUS):
            expected = types.get(typ, {"areaM2": 0, "records": 0})
            if item["id"] != identifier or item["type"] != typ or not close(item["areaM2"], expected["areaM2"]) or item["records"] != expected["records"]:
                raise ValueError("Property focus/type mismatch")
    for key in NUMBERS + (() if legacy else ("housingLivingM2", "housingNonlivingM2")):
        if not close(sum(row[key] or 0 for row in districts), document["city"][key]):
            raise ValueError("Property city total differs from its districts: " + key)
    return document


def write(workbook, output, *, source_date="2026-11-05", reference=None):
    result = build(workbook, source_date=source_date, reference=reference)
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    Path(output).write_text(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n", encoding="utf-8")
    return result
