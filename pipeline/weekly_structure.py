"""Aggregate-only Monday-to-Monday slide from the canonical weekly registry."""
from datetime import date, timedelta

import pandas as pd

from pipeline.commissioning_structure import NONRES_PATTERNS, STRUCTURE_LABELS
from pipeline.weekly_commissioning import CATEGORIES, DATE, YEAR, _date
from pipeline.weekly_ytd import add_comparisons


LABELS = dict(STRUCTURE_LABELS)
LABELS["other_housing"] = "Прочие жилые объекты"


def build_structure(rv, series, source_date):
    """Use (previous Monday, latest Monday], including the closing Monday.

    Totals use exactly the classified areas admitted by the weekly chart, without
    substituting measured-only sums or making new estimates of missing areas.
    No object identifiers or addresses leave this function.
    """
    cutoff = date.fromisoformat(source_date) if source_date else max(
        date.fromisoformat(metrics["total"]["weeks"][-1]["end"]) for metrics in series.values())
    end = cutoff - timedelta(days=cutoff.weekday())
    start = end - timedelta(days=7)
    year = end.year
    result = {"schemaVersion": 1, "available": False, "year": year,
              "sourceDate": source_date, "asOf": end.isoformat(),
              "periodStart": start.isoformat(), "periodEnd": end.isoformat(),
              "renovationAvailable": "Инвестор для Реновации" in rv, "rows": [], "notes": []}
    if str(year) not in series:
        result["notes"].append("Нет реестра за год последнего понедельника.")
        return result
    years = pd.to_numeric(rv[YEAR], errors="coerce")
    stamps = rv[DATE].map(_date)
    in_year = years.eq(year)
    dated = stamps.map(lambda stamp: stamp is not None and stamp.year == year and stamp <= end)
    selected = rv.loc[in_year & dated].copy()
    selected_dates = stamps.loc[selected.index]
    areas = selected[list(CATEGORIES.values())].apply(pd.to_numeric, errors="coerce")
    if not areas.map(lambda value: pd.notna(value) and float('-inf') < value < float('inf')).all().all():
        raise ValueError("Monday structure contains a non-finite classified area")
    selected[list(CATEGORIES.values())] = areas

    def totals(frame):
        column = lambda key: frame[CATEGORIES[key]]
        sum_of = lambda values: float(values.sum())
        subtype = frame.get("Подтип объекта", pd.Series("", index=frame.index)).fillna("").astype(str).str.strip().str.casefold()
        mkd, izhs = subtype.eq("мкд"), subtype.eq("ижс")
        living, mop, embedded, standalone = (column(key) for key in CATEGORIES)
        housing = living + mop
        values = {
            "total": sum_of(housing + embedded + standalone),
            "housing_objects": sum_of(housing + embedded),
            "mkd_total": sum_of(housing[mkd]) + sum_of(embedded),
            "mkd_residential": sum_of(living[mkd]), "mop": sum_of(mop[mkd]),
            "nonres_in_housing": sum_of(embedded), "izhs": sum_of(housing[izhs]),
            "other_housing": sum_of(housing[~mkd & ~izhs]),
            "residential_area": sum_of(living), "nonres_objects": sum_of(standalone),
            "nonres_total": sum_of(embedded + standalone),
        }
        industries = frame.get("Отрасли", pd.Series("", index=frame.index)).fillna("").astype(str).str.strip().str.casefold()
        assigned = pd.Series(False, index=frame.index)
        for key, pattern in NONRES_PATTERNS:
            mask = ~assigned & industries.str.contains(pattern, regex=True, na=False)
            values[key] = sum_of(standalone[mask])
            assigned |= mask
        values["other"] = sum_of(standalone[~assigned])
        return values

    current = totals(selected)
    # Subtract cumulative Monday totals. Jan 1 clips the week at the year edge.
    baseline = totals(selected.loc[selected_dates.map(lambda stamp: stamp <= start)])
    renovation = renovation_baseline = None
    if result["renovationAvailable"]:
        mask = selected["Инвестор для Реновации"].fillna("").astype(str).str.strip().str.casefold().eq("да")
        renovation = totals(selected.loc[mask])
        renovation_baseline = totals(selected.loc[mask & selected_dates.map(lambda stamp: stamp <= start)])
    for key, label in LABELS.items():
        result["rows"].append({"id": key, "label": label, "cumulativeM2": current[key],
                               "changeM2": current[key] - baseline[key],
                               "renovationM2": renovation[key] if renovation is not None else None,
                               "renovationChangeM2": renovation[key] - renovation_baseline[key] if renovation is not None else None})
    comparison = {str(year): {"total": {"weeks": [{"end": end.isoformat(), "cumulativeM2": current["total"]}]}}}
    add_comparisons(rv, comparison, source_date=source_date)
    result["yearComparison"] = comparison[str(year)]["total"]["weeks"][0]["yearComparison"]
    undated = rv.loc[in_year & stamps.map(lambda stamp: stamp is None or stamp.year != year), list(CATEGORIES.values())]
    if undated.apply(pd.to_numeric, errors="coerce").fillna(0).ne(0).any().any():
        result["notes"].append("Объекты без точной даты ввода не распределены по периодам.")
    result["available"] = True
    return result
