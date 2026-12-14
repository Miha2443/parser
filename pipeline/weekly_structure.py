"""Selected-week structure using current-register general and living areas."""
from bisect import bisect_left, bisect_right
from datetime import date, timedelta

import pandas as pd

from pipeline.commissioning_structure import NONRES_PATTERNS, STRUCTURE_LABELS
from pipeline.weekly_commissioning import CATEGORIES, DATE, YEAR, WEEKLY_HOUSING_TOTAL, WEEKLY_TOTAL, _date


LABELS = dict(STRUCTURE_LABELS)
LABELS.update(housing_total="Жильё, включая МОП", other_housing="Прочие жилые объекты")


def build_structure(rv, series, source_date):
    """Attach one aggregate structure to each selectable chart week.

    Cumulative areas end on the selected week's end, exactly like slide one.
    Changes retain the last closed [previous Monday, Monday) interval, shown
    separately. Prefix sums keep hourly export linear in the registry size.
    """
    areas = rv[list(CATEGORIES.values())].apply(pd.to_numeric, errors="coerce")
    areas = areas.replace([float('inf'), -float('inf')], 0).fillna(0)
    living, mop, embedded, standalone = (areas[CATEGORIES[key]] for key in ("housing", "mop", "embedded", "standalone"))
    text = lambda key: rv.get(key, pd.Series("", index=rv.index)).fillna("").astype(str).str.strip().str.casefold()
    subtype = text("Подтип объекта")
    mkd, izhs = subtype.eq("мкд"), subtype.eq("ижс")
    housing = pd.to_numeric(rv.get(WEEKLY_HOUSING_TOTAL, living + mop), errors="coerce").fillna(0)
    total = pd.to_numeric(rv.get(WEEKLY_TOTAL, housing + embedded + standalone), errors="coerce").fillna(0)
    values = pd.DataFrame({
        "total": total, "housing_total": housing,
        "housing_objects": housing + embedded, "mkd_total": housing.where(mkd, 0),
        "mkd_residential": living.where(mkd, 0), "mop": mop.where(mkd, 0),
        "nonres_in_housing": embedded, "izhs": housing.where(izhs, 0),
        "other_housing": housing.where(~mkd & ~izhs, 0), "residential_area": living,
        "nonres_objects": standalone, "nonres_total": embedded + standalone,
    }, index=rv.index)
    assigned = pd.Series(False, index=rv.index)
    industries = text("Отрасли")
    for key, pattern in NONRES_PATTERNS:
        mask = ~assigned & industries.str.contains(pattern, regex=True, na=False)
        values[key] = standalone.where(mask, 0)
        assigned |= mask
    values["other"] = standalone.where(~assigned, 0)
    keys = list(LABELS)
    renovation_available = "Инвестор для Реновации" in rv
    renovation = text("Инвестор для Реновации").eq("да")
    years = pd.to_numeric(rv[YEAR], errors="coerce")
    stamps = rv[DATE].map(_date)
    cutoff = date.fromisoformat(source_date) if source_date else max(
        date.fromisoformat(metrics["total"]["weeks"][-1]["end"]) for metrics in series.values())
    for year, metrics in series.items():
        year = int(year)
        in_year = years.eq(year)
        dated = stamps.map(lambda stamp: stamp is not None and stamp.year == year)
        indices = sorted(rv.index[in_year & dated], key=lambda index: stamps.loc[index])
        dates = [stamps.loc[index] for index in indices]
        prefix = values.loc[indices, keys].cumsum().to_numpy().tolist()
        reno_prefix = values.loc[indices, keys].mul(renovation.loc[indices], axis=0).cumsum().to_numpy().tolist()
        zero = [0.0] * len(keys)
        def through(boundary, *, reno=False, inclusive=True):
            position = (bisect_right if inclusive else bisect_left)(dates, boundary)
            return (reno_prefix if reno else prefix)[position - 1] if position else zero
        notes = []
        if areas.loc[in_year & ~dated].ne(0).any().any():
            notes.append("Объекты без точной даты ввода не распределены по периодам.")
        for position, week in enumerate(metrics["total"]["weeks"]):
            end = date.fromisoformat(week["end"])
            monday = end - timedelta(days=end.weekday())
            if end.weekday() == 6 and end < cutoff:
                monday = end + timedelta(days=1)
            start = monday - timedelta(days=7)
            current, last, baseline = through(end), through(monday, inclusive=False), through(start, inclusive=False)
            reno_current = through(end, reno=True)
            reno_last, reno_baseline = through(monday, reno=True, inclusive=False), through(start, reno=True, inclusive=False)
            rows = [{"id": key, "label": LABELS[key], "cumulativeM2": float(current[i]),
                     "changeM2": float(last[i] - baseline[i]),
                     "renovationM2": float(reno_current[i]) if renovation_available else None,
                     "renovationChangeM2": float(reno_last[i] - reno_baseline[i]) if renovation_available else None}
                    for i, key in enumerate(keys)]
            by_id = {row["id"]: row for row in rows}
            for key, metric in (("total", "total"), ("housing_total", "housing"), ("nonres_total", "nonresidential")):
                if abs(by_id[key]["cumulativeM2"] - metrics[metric]["weeks"][position]["cumulativeM2"]) > .02:
                    raise ValueError("Structure differs from the selected weekly chart totals")
                completed = next((w for w in metrics[metric]["weeks"] if w["end"] == (monday - timedelta(days=1)).isoformat()), None)
                if completed is not None and abs(by_id[key]["changeM2"] - completed["weekM2"]) > .02:
                    raise ValueError("Monday-to-Monday growth differs from the completed chart week")
            week["structure"] = {"schemaVersion": 2, "available": True, "year": year,
                                 "sourceDate": source_date, "asOf": end.isoformat(),
                                 "periodStart": start.isoformat(), "periodEnd": monday.isoformat(),
                                 "renovationAvailable": renovation_available, "rows": rows, "notes": notes,
                                 "yearComparison": week.get("yearComparison")}
    latest = series[str(max(int(year) for year in series))]["total"]["weeks"][-1]
    return latest["structure"]
