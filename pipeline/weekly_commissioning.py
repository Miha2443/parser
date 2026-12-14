"""Weekly Moscow commissioning from measured rows on the current RV sheet."""
from datetime import date, datetime, timedelta
import hashlib
import math
import re

import pandas as pd

from pipeline.annual_calculations import annual_headline_frame

REVISION = "weekly-msk-mosstat-primary-rv-independent-living-v10"
YEAR = "Год ввода по Мосстату"
DATE = "Дата ввода по Мосстату"
WEEKLY_TOTAL = "_weekly_total_m2"
WEEKLY_HOUSING_TOTAL = "_weekly_housing_total_m2"
CATEGORIES = {
    "housing": "category_жилое", "mop": "category_моп",
    "embedded": "category_нежилое_в_жилом", "standalone": "category_нежилое_отдельное",
}
METRICS = {
    "total": ("Вся недвижимость", tuple(CATEGORIES)),
    "housing": ("Жилая площадь", ("housing",)),
    "housing_total": ("Жильё, включая МОП", ("housing", "mop")),
    "nonresidential": ("Нежилые площади", ("embedded", "standalone")),
    "mop": ("МОП", ("mop",)),
}
ANNUAL = {"housing": "жильё", "mop": "МОП", "embedded": "нежилые_в_жилье", "standalone": "нежильё"}


def registry(data):
    frame = data["load_monitoring_2_0"].get("rv", pd.DataFrame())
    if frame.empty or not {YEAR, DATE, *CATEGORIES.values()} <= set(frame.columns):
        raise ValueError("Weekly report requires dated, classified Monitoring RV rows")
    # The weekly screen follows only the current register. Historical tabs may
    # contain valid rows for other reports, but they must not inflate this
    # source's weekly totals.
    if "source_sheet" in frame.columns:
        frame = frame.loc[frame["source_sheet"].astype(str).str.strip().eq("Реестр РВ")].copy()
        if frame.empty:
            raise ValueError("Weekly report requires rows from the Реестр РВ sheet")
    else:
        frame = frame.copy()

    # Keep a living-area value even when general area is blank, but do not
    # count it as newly commissioned general area. This is how reconstruction
    # rows avoid duplicating a building already counted in an earlier year.
    if "Общая площадь_measured" in frame.columns:
        measured = frame["Общая площадь_measured"].fillna(False).astype(bool)
    elif "Общая площадь" in frame.columns:
        normalized = frame["Общая площадь"].map(
            lambda value: value.replace("\xa0", "").replace(" ", "").replace(",", ".")
            if isinstance(value, str) else value)
        measured = pd.to_numeric(normalized, errors="coerce").notna()
    else:
        measured = pd.Series(False, index=frame.index)
    if "Общая площадь" in frame.columns:
        normalized = frame["Общая площадь"].map(
            lambda value: value.replace("\xa0", "").replace(" ", "").replace(",", ".")
            if isinstance(value, str) else value)
        general = pd.to_numeric(normalized, errors="coerce").replace([float("inf"), -float("inf")], pd.NA)
    else:
        general = pd.Series(pd.NA, index=frame.index, dtype="Float64")
    frame[WEEKLY_TOTAL] = general.where(measured, 0).fillna(0).astype(float)
    housing_scope = frame.get("Отрасли", pd.Series("", index=frame.index)).eq("Жилые объекты") & \
        frame.get("Группировка", pd.Series("", index=frame.index)).eq("Жилье")
    frame[WEEKLY_HOUSING_TOTAL] = frame[WEEKLY_TOTAL].where(housing_scope, 0.0)
    frame.loc[~measured, [CATEGORIES["mop"], CATEGORIES["embedded"], CATEGORIES["standalone"]]] = 0.0
    return frame


VISIBLE_METRICS = {"total": "Всего", "housing": "Жильё", "nonresidential": "Нежильё"}


def catalog(data):
    rv = registry(data)
    years = sorted({int(y) for y in pd.to_numeric(rv[YEAR], errors="coerce").dropna() if y >= 2023 and float(y).is_integer()}, reverse=True)
    if not years:
        raise ValueError("No commissioning registry years from 2023")
    return {"years": years, "metrics": [{"id": key, "label": label} for key, label in VISIBLE_METRICS.items()], "region": "Москва"}


def _date(value):
    # Never infer an exact week from a month or silently use the permit date.
    if isinstance(value, (pd.Timestamp, datetime)):
        return None if pd.isna(value) else value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        for pattern in ("%d.%m.%Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(value.strip(), pattern).date()
            except ValueError:
                pass
    return None


def periods(year, cutoff):
    first, last = date(year, 1, 1), min(date(year, 12, 31), cutoff)
    monday = first - timedelta(days=first.weekday())
    rows = []
    while monday <= last:
        iso = monday.isocalendar()
        start, end = max(first, monday), min(last, monday + timedelta(days=6))
        rows.append({"id": f"{iso.year}-W{iso.week:02d}", "week": iso.week, "weekYear": iso.year,
                     "start": start.isoformat(), "end": end.isoformat(),
                     "label": f"{iso.week}" + (f" / {iso.year}" if iso.year != year else "")})
        monday += timedelta(days=7)
    return rows


def _text(value):
    return "" if value is None or pd.isna(value) else str(value).strip()


def _amount(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def _metric_value(row, areas, metric):
    if metric == "total":
        return _amount(row.get(WEEKLY_TOTAL)) or 0.0
    if metric == "housing_total":
        return _amount(row.get(WEEKLY_HOUSING_TOTAL)) or 0.0
    return sum(areas[key] or 0 for key in METRICS[metric][1])


def week_comparison(rv, year, chosen, metric, source_dates):
    result = {"year": year - 1, "week": chosen["week"] if chosen else None,
              "currentStart": chosen["start"] if chosen else None, "currentEnd": chosen["end"] if chosen else None,
              "previousStart": None, "previousEnd": None,
              "currentM2": chosen["weekM2"] if chosen else None, "previousM2": None,
              "changeM2": None, "changePct": None, "status": "undated"}
    if chosen is None:
        return result
    result["status"] = "missing_year"
    if not pd.to_numeric(rv[YEAR], errors="coerce").eq(year - 1).any():
        return result
    cutoff = date(year - 1, 12, 31)
    if source_dates and max(source_dates).year == year - 1:
        cutoff = min(cutoff, max(source_dates))
    previous_weeks = periods(year - 1, cutoff)
    # Match the ISO week and its position relative to the reporting year. An
    # early January W01 must never be compared with the late December W01.
    previous = next((row for row in previous_weeks if row["week"] == chosen["week"] and
                     row["weekYear"] - (year - 1) == chosen["weekYear"] - year), None)
    result["status"] = "missing_week"
    if previous is None:
        return result
    current_start, current_end = date.fromisoformat(chosen["start"]), date.fromisoformat(chosen["end"])
    previous_start, previous_end = date.fromisoformat(previous["start"]), date.fromisoformat(previous["end"])
    monday = previous_start - timedelta(days=previous_start.weekday())
    start, end = monday + timedelta(days=current_start.weekday()), monday + timedelta(days=current_end.weekday())
    result["status"] = "period_mismatch"
    if start < previous_start or end > previous_end:
        return result
    result.update(previousStart=start.isoformat(), previousEnd=end.isoformat())
    result["status"] = "missing_area"
    def known_sum(metric_year, first, last):
        frame = rv.loc[pd.to_numeric(rv[YEAR], errors="coerce").eq(metric_year)]
        stamps = frame[DATE].map(_date)
        frame = frame.loc[stamps.map(lambda stamp: stamp is not None and first <= stamp <= last)]
        if metric in {"total", "housing_total"}:
            column = WEEKLY_TOTAL if metric == "total" else WEEKLY_HOUSING_TOTAL
            values = pd.to_numeric(frame[column], errors="coerce")
            return float(values.sum()) if values.notna().all() else None
        areas = frame[[CATEGORIES[key] for key in METRICS[metric][1]]].apply(pd.to_numeric, errors="coerce")
        return float(areas.sum().sum()) if areas.map(lambda value: _amount(value) is not None).all().all() else None
    previous_value = known_sum(year - 1, start, end)
    current_value = known_sum(year, current_start, current_end)
    if previous_value is None or current_value is None:
        return result
    result.update(previousM2=previous_value, changeM2=chosen["weekM2"] - previous_value,
                  changePct=(chosen["weekM2"] / previous_value - 1) * 100 if previous_value > 0 else None,
                  status="available")
    return result


def report(data, options, *, year=None, week=None, mode="cumulative", metric="total", view="summary", offset=0, limit=50):
    year = options["years"][0] if year is None else year
    if year not in options["years"] or mode not in {"cumulative", "week"} or metric not in METRICS:
        raise LookupError("Unknown weekly commissioning filter")
    rv = registry(data)
    frame = rv.loc[pd.to_numeric(rv[YEAR], errors="coerce").eq(year)]
    dated = frame[DATE].map(_date)
    source_dates = []
    for name in rv.get("source_file", pd.Series(dtype=str)).dropna().unique():
        match = re.search(r"monitoring_2_0_(\d{8})", str(name))
        if match:
            source_dates.append(datetime.strptime(match[1], "%Y%m%d").date())
    cutoff = date(year, 12, 31)
    if source_dates:
        if max(source_dates).year == year:
            cutoff = min(cutoff, max(source_dates))
    elif year == options["years"][0]:
        known = [d for d in dated if d is not None and d.year == year]
        if known:
            cutoff = max(known)
    weeks = periods(year, cutoff)
    selected_id = week or weeks[-1]["id"]
    if week is None:
        eligible = [stamp for (_, row), stamp in zip(frame.iterrows(), dated)
                    if stamp is not None and stamp.year == year and stamp <= cutoff and
                    (metric == "total" or _metric_value(row, {key: _amount(row[CATEGORIES[key]]) for key in CATEGORIES}, metric) != 0)]
        if eligible:
            iso = max(eligible).isocalendar()
            selected_id = f"{iso.year}-W{iso.week:02d}"
    if selected_id != "undated" and selected_id not in {row["id"] for row in weeks}:
        raise LookupError("Unknown commissioning week")
    index = {row["id"]: i for i, row in enumerate(weeks)}
    buckets = {row["id"]: {"valueM2": 0.0, "records": 0, "housingM2": 0.0, "livingM2": 0.0, "nonresidentialM2": 0.0, "renovationM2": 0.0, "renovationLivingM2": 0.0} for row in weeks}
    unknown, unknown_count, unknown_area_count, missing_values = 0.0, 0, 0, 0
    objects = []
    totals = dict.fromkeys(CATEGORIES, 0.0)
    measured = {column: pd.to_numeric(frame[column], errors="coerce") for column in CATEGORIES.values()}
    registry_total = 0.0
    for position, ((row_index, row), stamp) in enumerate(zip(frame.iterrows(), dated)):
        areas = {key: _amount(measured[column].iloc[position]) for key, column in CATEGORIES.items()}
        if any(value is None for value in areas.values()):
            missing_values += 1
        elif any(value != 0 for value in areas.values()) and "Общая площадь_measured" in row and not bool(row["Общая площадь_measured"]):
            missing_values += 1
        for key in totals:
            totals[key] += areas[key] or 0
        value = _metric_value(row, areas, metric)
        registry_total += value
        if stamp is not None and stamp.year == year and stamp <= cutoff:
            iso = stamp.isocalendar()
            bucket = buckets.get(f"{iso.year}-W{iso.week:02d}")
            if bucket is not None:
                bucket["housingM2"] += _amount(row.get(WEEKLY_HOUSING_TOTAL)) or 0.0
                bucket["livingM2"] += areas["housing"] or 0
                bucket["nonresidentialM2"] += (areas["embedded"] or 0) + (areas["standalone"] or 0)
                if _text(row.get("Инвестор для Реновации")).casefold() == "да":
                    bucket["renovationM2"] += _amount(row.get(WEEKLY_HOUSING_TOTAL)) or 0.0
                    bucket["renovationLivingM2"] += areas["housing"] or 0
        # A category filter's object list contains only contributing rows.
        contributes = metric == "total" or value != 0
        if not contributes:
            continue
        key = None
        if stamp is not None and stamp.year == year and stamp <= cutoff:
            iso = stamp.isocalendar()
            key = f"{iso.year}-W{iso.week:02d}"
        if key in buckets:
            buckets[key]["valueM2"] += value
            buckets[key]["records"] += 1
        else:
            key = None
            unknown += value
            unknown_count += 1
            # A real zero is valid, including when its week is not specified.
            # Count rows separately so opposite nonzero areas cannot hide each other.
            unknown_area_count += value != 0
        in_scope = key is None if selected_id == "undated" else key is not None and (index[key] <= index[selected_id] if mode == "cumulative" else key == selected_id)
        if in_scope:
            identifier = hashlib.sha256(f"{row.get('source_file', '')}|{row.get('source_sheet', '')}|{row_index}|{position}".encode()).hexdigest()[:20]
            objects.append({"id": identifier, "date": stamp.isoformat() if stamp else None, "week": key,
                            "permit": _text(row.get("№ РВ")), "uin": _text(row.get("УИН")),
                            "name": _text(row.get("Наименование объекта")), "address": _text(row.get("Адрес")),
                            "district": _text(row.get("Район")), "okrug": _text(row.get("Округ")),
                            "developer": _text(row.get("Группа компаний")), "industry": _text(row.get("Отрасли")),
                            "valueM2": value, **{key + "M2": amount for key, amount in areas.items()}})
    running, running_count = 0.0, 0
    for row in weeks:
        values = buckets[row["id"]]
        running += values["valueM2"]
        running_count += values["records"]
        row.update(weekM2=values["valueM2"], cumulativeM2=running, weekRecords=values["records"], cumulativeRecords=running_count,
                   **{key: values[key] for key in ("housingM2", "livingM2", "nonresidentialM2")})
    chosen = next((row for row in weeks if row["id"] == selected_id), None)
    selected_value = unknown if chosen is None else chosen["cumulativeM2" if mode == "cumulative" else "weekM2"]
    objects.sort(key=lambda row: (row["date"] or "", row["address"], row["id"]), reverse=True)
    if view == "objects":
        return {"year": year, "week": selected_id, "mode": mode, "metric": metric, "total": len(objects),
                "objects": objects[offset:] if limit is None else objects[offset:offset + limit]}
    static = data.get("load_vvod_static", {})
    annual_data = {**data, "load_vvod_static": {**static,
        "msk_total": static.get("msk_total", pd.DataFrame()).reindex(columns=["year", "жильё"]),
        "msk_nonres": static.get("msk_nonres", pd.DataFrame()).reindex(columns=["year", "нежильё", "нежилые_в_жилье"])}}
    annual_frame = annual_headline_frame(annual_data)
    control_rows = annual_frame.loc[pd.to_numeric(annual_frame["year"], errors="coerce").eq(year)]
    controls = {key: _amount(control_rows.iloc[0].get(column)) * 1e6 if not control_rows.empty and _amount(control_rows.iloc[0].get(column)) is not None else None for key, column in ANNUAL.items()}
    components = [{"id": key, "registryM2": totals[key], "annualM2": controls[key],
                   "differenceM2": controls[key] - totals[key] if controls[key] is not None else None} for key in CATEGORIES]
    expected = [controls[key] for key in METRICS[metric][1]]
    annual = sum(expected) if all(value is not None for value in expected) else None
    def structure(part):
        result = {key: sum(row[key] for row in part) for key in ("housingM2", "livingM2", "nonresidentialM2", "renovationM2", "renovationLivingM2")}
        result["totalM2"] = result["housingM2"] + result["nonresidentialM2"]
        if "Инвестор для Реновации" not in rv:
            result.update(renovationM2=None, renovationLivingM2=None)
        return result
    selected_index = index.get(selected_id)
    composition = None if selected_index is None else {"weekly": structure([buckets[selected_id]]),
        "cumulative": structure([buckets[row["id"]] for row in weeks[:selected_index + 1]])}
    return {"year": year, "week": selected_id, "mode": mode, "metric": metric, "metricLabel": METRICS[metric][0],
            "region": "Москва", "unit": "м²", "cutoff": cutoff.isoformat(), "weeks": weeks,
            "summary": {"valueM2": selected_value, "weekM2": chosen["weekM2"] if chosen else None,
                        "previousM2": chosen["cumulativeM2"] - chosen["weekM2"] if chosen else None, "records": len(objects)},
            "weekComparison": week_comparison(rv, year, chosen, metric, source_dates),
            "composition": composition,
            "reconciliation": {"annualM2": annual, "registryM2": registry_total, "datedM2": running,
                               "undatedM2": unknown, "undatedRecords": unknown_count, "undatedAreaRecords": unknown_area_count,
                               "differenceM2": annual - registry_total if annual is not None else None,
                               "missingValues": missing_values, "components": components,
                               "balanced": annual is not None and abs(annual - registry_total) <= .01},
            "notes": ["Недели — понедельник–воскресенье по дате ввода по Мосстату; границы недель обрезаны по отчётному году.",
                      "Записи без точной даты, с другим годом даты или после даты среза не распределяются по неделям.",
                      "Нулевая площадь — корректное значение; такие записи не считаются расхождением и сохраняются в перечне.",
                      "Перечень и суммы берутся только с листа «Реестр РВ». Строки без общей площади не увеличивают общий ввод, но заполненная жилая площадь учитывается отдельно. Суммы считаются без округления.",
                      "Годовой контроль берётся из общей функции страницы «Годовой ввод». Разница источников не распределяется по неделям.",
                      "Это ретроспектива текущего реестра: исправления источника могут изменить прошлые недели."]}
