"""Measured housing totals from the Monitoring 2011-2026 sheet, not inferred MOP."""
from decimal import Decimal, InvalidOperation
import re

import pandas as pd
from openpyxl.utils import get_column_letter


SHEET = "2011-2026"
COLUMNS = ["year", "housing_gross", "housing_living", *[
    "housing_source_" + field for field in
    ("file", "date", "sheet", "unit", "gross_value", "living_value", "gross_cell", "living_cell", "year_cell")
]]


def number(value):
    """Finite, nonnegative cached measurements; blanks/formulas stay unknown."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        value = Decimal(re.sub(r"\s+", "", str(value)).replace(",", "."))
    except InvalidOperation:
        return None
    return value if value.is_finite() and value >= 0 else None


def _text(value):
    return " ".join(str(value).casefold().split()) if pd.notna(value) else ""


def read_housing_areas(frame, source_file, source_date):
    """Read exact labelled rows and Итого columns, retaining source-cell evidence.

    The difference of these rows also contains embedded nonresidential space.
    Its subtraction belongs to the annual calculation using its existing trace.
    """
    empty = pd.DataFrame(columns=COLUMNS)
    if frame.shape[1] < 3:
        return empty
    years = {}
    for header in range(min(12, len(frame))):
        found = [(int(value), col) for col, raw in enumerate(frame.iloc[header])
                 if (value := number(raw)) is not None and value == int(value) and 2011 <= value <= 2026]
        if len(found) >= 10:
            if len({year for year, _ in found}) != len(found):
                raise ValueError("Duplicate year in Monitoring housing totals")
            years = dict(found)
            break
    if not years:
        return empty
    section, selected = "", {}
    for index in range(header + 1, len(frame)):
        label = _text(frame.iat[index, 1])
        section = label or section
        if section != "жилые объекты":
            continue
        metric = re.sub(r"\s+", "", _text(frame.iat[index, 2]))
        key = {"общаяпл.(т.кв.м.)": "gross", "жилаяпл.(т.кв.м.)": "living"}.get(metric)
        if key:
            if key in selected:
                raise ValueError("Duplicate labelled row in Monitoring housing totals")
            selected[key] = index
    if set(selected) != {"gross", "living"}:
        return empty
    rows = []
    for year, col in sorted(years.items()):
        # A year is followed by budget/nonbudget columns: admit only its total.
        if header + 1 >= len(frame) or _text(frame.iat[header + 1, col]) != "итого":
            continue
        gross = number(frame.iat[selected["gross"], col])
        living = number(frame.iat[selected["living"], col])
        letter = get_column_letter(col + 1)
        rows.append({
            "year": year, "housing_gross": float(gross / 1000) if gross is not None else None,
            "housing_living": float(living / 1000) if living is not None else None,
            "housing_source_file": source_file, "housing_source_date": source_date,
            "housing_source_sheet": SHEET, "housing_source_unit": "тыс. м²",
            "housing_source_gross_value": float(gross) if gross is not None else None,
            "housing_source_living_value": float(living) if living is not None else None,
            "housing_source_gross_cell": f"{letter}{selected['gross'] + 1}",
            "housing_source_living_cell": f"{letter}{selected['living'] + 1}",
            "housing_source_year_cell": f"{letter}{header + 1}",
        })
    return pd.DataFrame(rows, columns=COLUMNS)
