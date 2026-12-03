"""Two-sheet, version-pinned exports streamed from the original property workbook.

Only aggregate selection parameters reach the browser. The server filters the
original rows once and writes XLSX incrementally, including a full-city export.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
from pathlib import Path
import re

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from backend.profile_service import SourceUnavailable
from pipeline.moscow_property import normalized, placeholder_row

MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
METRIC_HEADERS = ["Территория", "Общая площадь, м²", "Жилые объекты — общая площадь, м²",
                  "Жилые объекты — жилая площадь, м²", "Нежилые объекты, м²", "Доля нежилых объектов, %",
                  "СОЦ-БЫТ, м²", "МПТ, м²", "ЖКХ, м²", "Население на 01.01.2025",
                  "Нежилая площадь на жителя, м²", "Записей"]
_HEADER_FILL = PatternFill("solid", fgColor="263D4C")
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_TOTAL_FILL = PatternFill("solid", fgColor="EAF0F3")


def metric_row(item, label):
    return [label, *[item[key] for key in ("totalM2", "housingM2", "housingLivingM2", "nonresidentialM2", "nonresidentialPercent")],
            *[next(group["areaM2"] for group in item["groups"] if group["id"] == identifier) for identifier in ("social", "mpt", "utilities")],
            item["population"], item["nonresidentialPerPersonM2"], item["records"]]


def _append(sheet, values, *, header=False, total=False, numeric_columns=()):
    cells = []
    for column, value in enumerate(values, 1):
        cell = WriteOnlyCell(sheet, value=value)
        if isinstance(value, str):
            cell.data_type = "s"  # Never execute formulas from addresses or labels.
        if header:
            cell.fill, cell.font = _HEADER_FILL, _HEADER_FONT
            cell.alignment = Alignment(wrap_text=True, vertical="center")
        elif total:
            cell.fill, cell.font = _TOTAL_FILL, Font(bold=True)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and column in numeric_columns:
            cell.number_format = '#,##0.00'
        cells.append(cell)
    sheet.append(cells)


def _group_name(item):
    return {"housing": "Жилые объекты", "other": "Нежилые объекты", "social": "СОЦ-БЫТ", "mpt": "МПТ", "utilities": "ЖКХ"}[item["group"]]


def summary_sheet(book, report, districts, kind):
    sheet = book.create_sheet("Сводка")
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = Worksheet.PAPERSIZE_A3
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    sheet.print_title_rows = "1:9"
    sheet.freeze_panes = "B10"
    width = len(METRIC_HEADERS) if kind == "map" else 7
    for column in range(1, width + 1):
        sheet.column_dimensions[get_column_letter(column)].width = (38 if column == 1 else 25) if kind == "map" else (20, 36, 48, 25, 24, 24, 14)[column-1]
    sheet.row_dimensions[9].height = 40
    _append(sheet, ["Существующее положение Москвы · " + ("итоги территорий" if kind == "map" else "площадь по назначению")], total=True)
    _append(sheet, ["Территория", report["selected"]["name"]])
    _append(sheet, ["Дата среза", report["sourceDate"]])
    _append(sheet, ["Версия данных", report["version"]])
    _append(sheet, ["Источник", report["source"]["file"], report["source"]["rawSheet"]])
    _append(sheet, ["Единицы площади", "м²; исходные значения без округления до тысяч/миллионов"])
    _append(sheet, ["Состав", "Общий итог и строки районов — разные уровни; не складывайте их повторно. Строки реестра не являются уникальными зданиями."])
    _append(sheet, ["Выбранных районов", len(districts)])
    if kind == "map":
        _append(sheet, METRIC_HEADERS, header=True)
        _append(sheet, metric_row(report["selected"], "Всего"), total=True, numeric_columns=range(2, 10))
        for item in districts:
            _append(sheet, metric_row(item, item["name"]), numeric_columns=range(2, 10))
        row_count = 10 + len(districts)
    else:
        _append(sheet, ["Уровень", "Территория", "Назначение", "Группа", "Площадь, м²", "Доля общей площади, %", "Записей"], header=True)
        row_count = 9
        for scope, item, name in [("Общий итог", report["selected"], "Всего"), *[("Район", item, item["name"]) for item in districts]]:
            _append(sheet, [scope, name, "Всего", None, item["totalM2"], 100 if item["totalM2"] else None, item["records"]], total=True, numeric_columns=(5, 6))
            row_count += 1
            for category in item["categories"]:
                share = category["areaM2"] / item["totalM2"] * 100 if item["totalM2"] else None
                _append(sheet, ["Назначение", name, category["label"], _group_name(category), category["areaM2"], share, category["records"]], numeric_columns=(5, 6))
                row_count += 1
    sheet.auto_filter.ref = f"A9:{get_column_letter(width)}{row_count}"
    return sheet


def write_export(service, report, kind, output):
    """Return verified object-row count. Partial or changed inputs never download."""
    if kind not in {"map", "categories"}:
        raise ValueError("Unknown property export kind")
    data = service._load(report["sourceDate"])
    if data["version"] != report["version"]:
        raise HTTPException(409, "Данные изменились. Обновите страницу перед скачиванием.")
    selected_ids = set(report["selection"]["districtIds"]) or {item["id"] for item in data["districts"]}
    districts = [item for item in data["districts"] if item["id"] in selected_ids]
    raw = service.workbook_path(report["sourceDate"])
    expected_hash = report["source"]["sha256"]
    with raw.open("rb") as handle:
        actual_hash = hashlib.file_digest(handle, "sha256").hexdigest()
    if actual_hash != expected_hash:
        raise SourceUnavailable("Original property workbook checksum mismatch")
    canonical = {normalized(item["name"]): item for item in data["districts"]}
    actual = defaultdict(lambda: [0.0, 0])
    count = 0
    book = Workbook(write_only=True)
    source = None
    try:
        summary_sheet(book, report, districts, kind)
        objects = book.create_sheet("Объекты")
        objects.freeze_panes = "D2"
        for index, width in enumerate((20, 15, 30, 65, 24, 42, 42, 22, 22, 22, 22, 22, 26, 26), 1):
            objects.column_dimensions[get_column_letter(index)].width = width
        source = load_workbook(raw, read_only=True, data_only=True)
        sheet = source[report["source"]["rawSheet"]]
        headers = next(sheet.values)
        if len(headers) != 11 or "Общая площадь" not in str(headers[9]):
            raise SourceUnavailable("Unexpected property registry structure")
        _append(objects, ["Строка источника", *[" ".join(str(value or "").split()) for value in headers], "Класс дашборда", "Функциональная группа"], header=True)
        categories = {item["id"]: item for item in report["selected"]["categories"]}
        for index, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), 2):
            if all(value is None for value in row) or placeholder_row(row):
                continue
            name = str(row[1]).strip() if row[1] else "Без района"
            district = canonical.get(normalized(name))
            if district is None:
                raise SourceUnavailable("Property object has an unknown district")
            if district["id"] not in selected_ids:
                continue
            label = " ".join(str(row[4] or "").split())
            match = re.match(r"^(\d{2})\s+", label)
            category = "dachas" if label == "Дачи" else match[1] if match else None
            if category not in categories:
                raise SourceUnavailable("Object category is absent from the displayed summary")
            actual[category][0] += row[9]
            actual[category][1] += 1
            _append(objects, [index, *row, "Жилые объекты" if category == "01" else "Нежилые объекты", _group_name(categories[category])], numeric_columns=range(8, 13))
            count += 1
        expected = {item["id"]: item for item in report["selected"]["categories"]}
        if (count != report["selected"]["records"] or set(actual) != set(expected)
                or any(values[1] != expected[key]["records"] or abs(values[0] - expected[key]["areaM2"]) > .01 for key, values in actual.items())):
            raise SourceUnavailable("Export object rows do not reconcile with the displayed summary")
        objects.auto_filter.ref = f"A1:N{count+1}"
        book.save(output)
    except BaseException:
        # Finalize write-only worksheet streams into a private disposable file
        # so openpyxl can remove its XML scratch files; never publish that file.
        try:
            book.save(output)
        except Exception:
            pass
        Path(output).unlink(missing_ok=True)
        raise
    finally:
        if source is not None:
            source.close()
        book.close()
    with raw.open("rb") as handle:
        current_hash = hashlib.file_digest(handle, "sha256").hexdigest()
    if current_hash != expected_hash or service._load(report["sourceDate"])["version"] != report["version"]:
        Path(output).unlink(missing_ok=True)
        raise HTTPException(409, "Источник изменился во время выгрузки. Обновите страницу и повторите скачивание.")
    return count
