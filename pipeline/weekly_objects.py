"""Allowlisted LAN object cards from the current RV sheet used by weekly totals."""
import hashlib
import re

import pandas as pd

from pipeline.weekly_commissioning import CATEGORIES, DATE, YEAR, WEEKLY_HOUSING_TOTAL, _amount, _date


CAPACITIES = {"flats": "Количество квартир", "kindergarten": "Места в ДОУ", "school": "Места в СОШ",
              "visits": "Посещения в смену в поликлиниках", "beds": "Койки в больницах",
              "parking": "Машиномест", "rooms": "Номерной фонд", "apartments": "Количество апартаментов"}


def build_objects(rv, series):
    records, sums = [], {}
    weeks = {(int(year), week["id"]): week for year, metrics in series.items() for week in metrics["total"]["weeks"]}
    for position, row in enumerate(rv.to_dict("records")):
        year, stamp = _amount(row.get(YEAR)), _date(row.get(DATE))
        if year is None or not year.is_integer() or stamp is None or stamp.year != int(year):
            continue
        year = int(year)
        iso = stamp.isocalendar()
        week_id = f"{iso.year}-W{iso.week:02d}"
        week = weeks.get((year, week_id))
        if week is None or not week["start"] <= stamp.isoformat() <= week["end"]:
            continue
        def text(key):
            value = row.get(key)
            return "" if value is None or pd.isna(value) else str(value).strip()
        amounts = {key: _amount(row.get(column)) or 0.0 for key, column in CATEGORIES.items()}
        living = amounts["housing"]
        housing = _amount(row.get(WEEKLY_HOUSING_TOTAL))
        if housing is None:
            housing = living + amounts["mop"]
        nonres = amounts["embedded"] + amounts["standalone"]
        subtype, industry = text("Подтип объекта"), text("Отрасли")
        linear = re.search(r"улицы и дороги|автомобильная дорога|путепровод|эстакада|линейный объект|трубопровод|кабельная линия", " ".join((subtype, industry, text("ФНО"))), re.I)
        if housing == nonres == 0 and ((_amount(row.get("Протяженность")) or 0) > 0 or linear):
            continue
        groups = [(group, amount) for group, amount in (("housing", housing), ("nonresidential", nonres)) if amount != 0]
        if not groups:
            residential = industry.casefold() == "жилые объекты" and text("Группировка").casefold().replace("ё", "е") == "жилье"
            groups = [("housing" if residential or subtype.casefold() in {"мкд", "ижс"} and not industry else "nonresidential", 0.0)]
        total = sums.setdefault((year, week_id), {"housing": 0.0, "nonresidential": 0.0, "living": 0.0})
        for group, amount in groups:
            total[group] += amount
            if group == "housing":
                total["living"] += living
            measured = row.get("Общая площадь_measured", True)
            known = amount != 0 or (pd.notna(measured) and bool(measured))
            kind = subtype if subtype in {"ИЖС", "1-е этажи МКД", "Подземный паркинг"} else text("ФНО") or subtype or industry or "Объект"
            record = {
                "id": hashlib.sha256(f"{text('source_sheet')}|{text('source_row')}|{position}|{group}".encode()).hexdigest()[:20],
                "year": year, "week": week_id, "date": stamp.isoformat(), "group": group, "sector": industry,
                "type": kind, "subtype": subtype, "name": text("Коммерческое наименование"),
                "description": text("Наименование объекта"), "address": text("Адрес"),
                "okrug": text("Округ"), "district": text("Район"), "areaM2": float(amount), "areaKnown": bool(known),
                # Monitoring's category_жилое is residential floor area; МОП is
                # already represented separately in areaM2 and is not living area.
                "livingM2": float(living) if group == "housing" else 0.0,
                "renovation": text("Инвестор для Реновации").casefold() == "да" if "Инвестор для Реновации" in rv else None,
            }
            record.update({key: value if (value := _amount(row.get(column))) is not None and value >= 0 else None
                           for key, column in CAPACITIES.items()})
            records.append(record)
    for (year, week_id), week in weeks.items():
        total = sums.get((year, week_id), {"housing": 0.0, "nonresidential": 0.0, "living": 0.0})
        index = next(i for i, item in enumerate(series[str(year)]["total"]["weeks"]) if item["id"] == week_id)
        for metric in ("housing", "nonresidential"):
            expected = series[str(year)][metric]["weeks"][index]["weekM2"]
            if abs(total[metric] - expected) > .02:
                raise ValueError("Object cards differ from the canonical weekly totals")
        expected_living = series[str(year)]["housing"]["weeks"][index].get("livingWeekM2")
        if expected_living is None or abs(total["living"] - expected_living) > .02:
            raise ValueError("Object living areas differ from the canonical weekly Monitoring totals")
    records.sort(key=lambda row: (row["year"], row["week"], row["group"], -row["areaM2"], row["id"]))
    return {"schemaVersion": 2, "records": records}
