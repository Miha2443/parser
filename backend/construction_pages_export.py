"""Complete version-pinned construction workbooks, without display rounding."""
from backend.excel_precision import precise_workbook
from io import BytesIO
from datetime import date, datetime

from openpyxl import Workbook


def _safe(value):
    return "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value


def _leaves(value, path=""):
    if isinstance(value, dict) and value:
        for key, item in value.items():
            escaped = str(key).replace("~", "~0").replace("/", "~1")
            yield from _leaves(item, path + "/" + escaped)
    elif isinstance(value, list) and value:
        for index, item in enumerate(value):
            yield from _leaves(item, path + "/" + str(index))
    else:
        kind = "null" if value is None else "object" if isinstance(value, dict) else "array" if isinstance(value, list) else type(value).__name__
        yield [path, kind, None if isinstance(value, (dict, list)) else value]


def export_workbook(payload, permit_details=None):
    book = Workbook()
    book.remove(book.active)

    def sheet(name, headers, rows):
        tab = book.create_sheet(name)
        for row in [headers, *rows]:
            # Notes and source strings are untrusted even when they are labels.
            tab.append([_safe(value) for value in row])
        tab.freeze_panes = "A2"
        tab.auto_filter.ref = tab.dimensions
        for column in tab.columns:
            tab.column_dimensions[column[0].column_letter].width = 30
        return tab

    if "permits" in payload and permit_details is not None:
        descriptions = []
        for scope, title in (("main", "РС объекты 2011-2021"), ("structure", "РС структура 2011-2021")):
            details = permit_details[scope]
            raw_tab = sheet(title, details["headers"], details["rows"])
            for row in raw_tab:
                for cell in row:
                    if isinstance(cell.value, (date, datetime)):
                        cell.number_format = "dd.mm.yyyy"
            descriptions.extend([[scope, path.lstrip("/").replace("/", "."), value]
                                 for path, _, value in _leaves({
                                     "sheet": title, "source": details["source"],
                                     "selection": details["selection"], "rows": len(details["rows"]),
                                     "notes": details["notes"],
                                 })])
        sheet("РС расшифровка", ["Область", "Параметр", "Значение"], descriptions)

    sheet("Report", ["Field", "Value"], [[field, payload[field]] for field in ("schemaVersion", "version", "generatedAt")])
    source = payload["source"]
    sheet("Sources", ["Field", "Value"], [["date", source["date"]]] + [["file", name] for name in source["files"]] +
          [[issue["level"], issue["message"]] for issue in source["issues"]])
    sheet("Notes", ["Note"], [[note] for note in payload["notes"]])
    if "permits" in payload:
        selection = payload["selection"]
        sheet("Selection", ["Field", "Value"], [[path.lstrip("/").replace("/", "."), value]
                                                  for path, _, value in _leaves(selection)])
        sheet("Controls", ["JSON pointer", "Type", "Value"], list(_leaves(payload["controls"])))
        table = payload["permits"]
        sheet("Permits", ["Исходный итог, не обязательно полный год" if col["id"] == "За год, тыс. м²" else col["label"]
                          for col in table["columns"]] or ["No data"],
              [[row.get(col["id"]) for col in table["columns"]] for row in table["rows"]])
        chart = table["chart"]
        sheet("Permit Chart (Legacy)", ["Year", "Raw period", "Legacy remainder (not presentation)",
                                          "Raw source total (may be partial)", "Raw growth pct"],
              [[year] + [chart[field][index]["value"] for field in ("period", "remainder", "totals", "growth")]
               for index, year in enumerate(chart["x"])] if chart else [])
        presentation = table["presentation"]["rows"]
        presentation_fields = ["year", "selected", "annualActual", "annualForecast", "basis", "difference", "remainder",
                               "growth", "periodComplete", "annualComplete", "observedThrough"]
        sheet("Permit Presentation", presentation_fields, [[row.get(field) for field in presentation_fields] for row in presentation])
        sheet("Permit Evidence", ["Year", "Evidence"], [[row["year"], ref] for row in presentation for ref in row["evidence"]])
        for name, variant in payload.get("areaVariants", {}).items():
            points = variant["permits"]["presentation"]["rows"]
            sheet(f"Permit {name} Area", presentation_fields, [[row.get(field) for field in presentation_fields] for row in points])
            sheet(f"Permit {name} Evidence", ["Year", "Evidence"], [[row["year"], ref] for row in points for ref in row["evidence"]])
        coverage = payload["controls"]["structure"]["coverage"]
        sheet("Structure Coverage", ["Block", "Year", "Months", "Complete months", "Full year", "Observed through"],
              [[row["blockId"], row["year"], ",".join(map(str, row["months"])), ",".join(map(str, row["completeMonths"])),
                row["annualComplete"], row["observedThrough"]] for row in coverage])
        sheet("Structure Evidence", ["Block", "Year", "Evidence"],
              [[row["blockId"], row["year"], ref] for row in coverage for ref in row["evidence"]])
        forecast = payload["forecast"]
        fields = ["year", "value", "housing_living", "housing_total", "mop_embedded", "nonresidential",
                  "offices", "industry", "social", "trade", "hotels", "other"]
        sheet("Forecast", fields, [[row[field] for field in fields] for row in forecast["rows"]])
        sheet("Forecast Sources", ["Year", "Field", "File", "Sheet", "Cell"],
              [[row["year"], field, forecast["source"]["file"], forecast["source"]["sheet"], address]
               for row in forecast["rows"] for field, address in row["cells"].items()])
        sheet("Forecast Notes", ["Field", "Value"], [["unit", forecast["unit"]], ["unitBasis", forecast["unitBasis"]]] +
              [["note", note] for note in forecast["notes"]])
        for index, block in enumerate(payload["breakdowns"], 1):
            sheet(f"Breakdown {index}", [column["label"] for column in block["columns"]] + ["periodComplete", "annualComplete"],
                  [[row.get(column["id"]) for column in block["columns"]] + [row["periodComplete"], row["annualComplete"]]
                   for row in block["rows"]])
            sheet(f"Breakdown {index} Notes", ["Field", "Value"],
                  [[key, block[key]] for key in ("id", "title", "unit", "periodLabel", "aggregateField")] + [["note", note] for note in block["notes"]])
    else:
        sheet("Region", ["Field", "Value"], list(payload["region"].items()))
        for block in ("construction", "sales"):
            item = payload[block]
            sheet(block.title(), ["Field", "Value"],
                  [[key, value] for key, value in (item["period"] or {}).items()] + list((item["metrics"] or {}).items()))
            fields = ["living", "total"] if block == "construction" else sorted({key for row in item["history"] for key in row["metrics"]})
            sheet(block.title() + " History", ["Period", "Label", "Report date", "Source file", *fields],
                  [[row["period"], row["label"], row["reportDate"], row["sourceFile"]] +
                   [(row if block == "construction" else row["metrics"]).get(field) for field in fields]
                   for row in item["history"]])
    # Scalar leaves avoid Excel's single-cell JSON truncation and include every
    # control, source note, null, chart point and forecast-cell address verbatim.
    leaves = []
    for path, kind, value in _leaves(payload):
        if isinstance(value, str) and len(value) > 30000:
            for offset in range(0, len(value), 30000):
                leaves.append([path, kind, offset // 30000, value[offset:offset + 30000]])
        else:
            leaves.append([path, kind, 0, value])
    sheet("Full Payload", ["JSON pointer", "Type", "Part", "Value"], leaves)
    buffer = BytesIO()
    precise_workbook(book)
    book.save(buffer)
    book.close()
    return buffer.getvalue()
