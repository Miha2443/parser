"""UI-independent local data loaders.

DataAccess owns paths, read mode, manifest/index caches and diagnostics. It never
imports Streamlit or writes data. Consumers supply an immutable DataContext.
"""
from __future__ import annotations

import os
import json
import math
import re
import fnmatch
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from pipeline import paths
from pipeline.source_records import file_sha256, source_record_id


@dataclass(frozen=True)
class DataContext:
    root: Path
    downloads: Path | None = None
    use_marts: bool = True
    require_marts: bool = False

    def __post_init__(self):
        object.__setattr__(self, "root", Path(self.root).resolve())
        object.__setattr__(self, "downloads", Path(self.downloads).resolve() if self.downloads is not None else self.root / "downloads")

    @classmethod
    def from_environment(cls):
        root = Path(os.environ.get("PARSER_ROOT", paths.ROOT))
        downloads = Path(os.environ.get("PARSER_DOWNLOADS", root / "downloads"))
        return cls(root, downloads,
                   os.environ.get("PARSER_USE_REALTY_MARTS", "1").strip().lower() not in {"0", "false", "no", "off"},
                   os.environ.get("PARSER_REQUIRE_REALTY_MARTS", "0").strip().lower() in {"1", "true", "yes", "on"})

    def cache_key(self) -> tuple:
        return (str(self.root), str(self.downloads), self.use_marts, self.require_marts)


def file_signature(path: Path) -> tuple:
    """Cheap publication token; detects replacements without reading file contents."""
    try:
        stat = path.stat()
        return (str(path.resolve()), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino)
    except FileNotFoundError:
        return (str(path.resolve()), None)


def _excel_sheet_names(path: Path) -> list[str]:
    with pd.ExcelFile(path) as workbook:
        return list(workbook.sheet_names)


def _load_static_vvod_rs(path: Path) -> dict[str, pd.DataFrame]:
    """Read approved 2011–2025 Moscow annual input/permit controls."""
    empty = {
        "input": pd.DataFrame(columns=["year", "kind", "value_million_m2"]),
        "permits": pd.DataFrame(columns=["year", "kind", "value_thousand_m2"]),
    }
    if not path.is_file():
        return empty
    try:
        frame = pd.read_excel(path, sheet_name=0, header=None)
    except (OSError, ValueError):
        return empty
    rows: list[dict] = []
    for year_col, permit_col, input_col, kind in (
        (0, 1, 2, "housing"),
        (4, 5, 6, "nonresidential"),
    ):
        for row_index in range(1, len(frame)):
            year = pd.to_numeric(frame.iat[row_index, year_col], errors="coerce")
            permits = pd.to_numeric(frame.iat[row_index, permit_col], errors="coerce")
            input_value = pd.to_numeric(frame.iat[row_index, input_col], errors="coerce")
            if pd.isna(year) or not 2011 <= int(year) <= 2025:
                continue
            rows.append({
                "year": int(year),
                "kind": kind,
                "value_thousand_m2": float(permits) if pd.notna(permits) else float("nan"),
                "value_million_m2": float(input_value) / 1000 if pd.notna(input_value) else float("nan"),
            })
    if not rows:
        return empty
    data = pd.DataFrame(rows)
    return {
        "input": data[["year", "kind", "value_million_m2"]].dropna(subset=["value_million_m2"]),
        "permits": data[["year", "kind", "value_thousand_m2"]].dropna(subset=["value_thousand_m2"]),
    }

MONTH_NAMES_RU = [
    "январь", "февраль", "март", "апрель", "май", "июнь",
    "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
]

MONTH_SHORT_RU = [
    "янв", "фев", "мар", "апр", "май", "июн",
    "июл", "авг", "сен", "окт", "ноя", "дек",
]

QUARTER_NAMES_RU = ["I квартал", "II квартал", "III квартал", "IV квартал"]

QUARTER_ROMAN = ["I", "II", "III", "IV"]

NA_INDICATORS = ["gdp_rf", "gdp_per_capita_rf", "vrp_msk", "vds_msk", "vds_rf", "vds_msk_legacy"]

KVART_REGION_NAME_MARKERS = (
    " область",
    " край",
    " республика",
    " автоном",
    " округ",
    "город ",
    "г.",
    "санкт-петербург",
    "москва",
)

ERZ_NAKOPL_SCHEMA_VERSION = 2

RASPROD_TABLE_SHEETS = ["fed_okruga", "regions", "developers", "by_dev_volume", "by_population", "by_class"]


def month_label(year: int, month: int) -> str:
    """Подпись месяца на оси X: «янв 24»."""
    return f"{MONTH_SHORT_RU[int(month) - 1]} {int(year) % 100:02d}"


def quarter_label(year: int, quarter: int) -> str:
    """Подпись квартала: «I кв 24»."""
    return f"{QUARTER_ROMAN[int(quarter) - 1]} кв {int(year) % 100:02d}"


def format_thousands(value: float, digits: int = 0) -> str:
    """Русский формат: разделитель тысяч — неразрывный пробел."""
    if pd.isna(value):
        return ""
    return f"{value:,.{digits}f}".replace(",", " ")


def _add_january_ytd(df: pd.DataFrame) -> pd.DataFrame:
    """YTD за январь = значение за январь (с начала года к январю = сам январь).

    В исходниках ЗП «период с начала года» начинается с «январь-февраль», т.е.
    января в ytd нет. Достраиваем его из месячных данных, чтобы он был на
    графиках «по месяцам с начала года».
    """
    jan = df[(df["period_type"] == "month") & (df["month"] == 1)].copy()
    if jan.empty:
        return df
    jan["period_type"] = "ytd"
    combined = pd.concat([df, jan], ignore_index=True)
    return combined.drop_duplicates(
        subset=["indicator_id", "view", "region", "year", "month", "period_type"],
        keep="first",
    ).reset_index(drop=True)


def latest_loaded_at(df: pd.DataFrame) -> str:
    if df.empty or "loaded_at" not in df.columns:
        return "—"
    ts = pd.to_datetime(df["loaded_at"]).max()
    return ts.strftime("%d.%m.%Y %H:%M")


def latest_period(df: pd.DataFrame) -> str:
    """«Последний доступный период» в формате «январь-декабрь 2024»."""
    if df.empty:
        return "—"
    months_only = df[df["period_type"].isin(["month", "month_to_month"])]
    if months_only.empty:
        return "—"
    last_year = int(months_only["year"].max())
    last_month = int(months_only[months_only["year"] == last_year]["month"].max())
    return f"январь–{MONTH_NAMES_RU[last_month - 1]} {last_year}"


def _parse_monitoring_housing_history(frame: pd.DataFrame) -> pd.DataFrame:
    """Read only the named housing block, never repeated years in IHS/MKD/RS."""
    columns = ["year", "month", "value_thousand_m2"]
    empty = pd.DataFrame(columns=columns)
    if frame.shape[1] < 18:
        return empty
    def text(value):
        return re.sub(r"\s+", " ", str(value)).strip().casefold() if pd.notna(value) else ""
    titles = [index for index in range(len(frame)) if text(frame.iat[index, 5]) == "ввод жилья"]
    if not titles:
        return empty
    if len(titles) != 1:
        raise ValueError("Monitoring housing history has multiple named housing blocks")
    start = titles[0] + 1
    end = len(frame)
    for index in range(start, len(frame)):
        label = text(frame.iat[index, 5])
        year = _to_float(frame.iat[index, 5])
        if label and label != "год" and pd.isna(year):
            end = index
            break
    months = ["январь", "февраль", "март", "апрель", "май", "июнь",
              "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]
    headers = [index for index in range(start, end)
               if [text(value) for value in frame.iloc[index, 6:18]] == months]
    if not headers:
        return empty
    if len(headers) != 1:
        raise ValueError("Monitoring housing history has multiple month headers")
    rows, periods = [], set()
    for index in range(headers[0] + 1, end):
        year = _to_float(frame.iat[index, 5])
        if pd.isna(year):
            continue
        if not math.isfinite(year) or year <= 0 or year != int(year):
            raise ValueError("Monitoring housing history contains an invalid year")
        for month, column in enumerate(range(6, 18), 1):
            raw = frame.iat[index, column]
            value = float("nan") if str(raw).strip().startswith(("<", ">")) else _to_float(raw)
            if pd.isna(value):
                continue
            if not math.isfinite(value) or value < 0:
                raise ValueError("Monitoring housing history contains an invalid measurement")
            period = (int(year), month)
            if period in periods:
                raise ValueError("Monitoring housing history contains duplicate year/month")
            periods.add(period)
            rows.append({"year": int(year), "month": month, "value_thousand_m2": value})
    return pd.DataFrame(rows, columns=columns)


def _parse_kvart_number(value) -> float | None:
    """Parse measurements; a bound such as «<1» is not an exact value."""
    if value is None:
        return None
    s = str(value).strip().replace("\xa0", "").replace(" ", "")
    if not s or s in ("-", "—"):
        return None
    if s.startswith("<"):
        return None
    s = s.replace("%", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _kvart_empty() -> dict:
    return {
        "apartments": pd.DataFrame(),
        "distribution": pd.DataFrame(),
        "developers": pd.DataFrame(),
        "regions": pd.DataFrame(),
        "apartments_per_dev": pd.DataFrame(),
        "report_date": "",
        "regions_available": [],
    }


def _kvart_df(rows: list[dict], num_cols: list[str]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    for c in num_cols:
        if c in df.columns:
            df[f"{c}_num"] = df[c].apply(_parse_kvart_number)
    return df


def _kvart_normalize_frames(payload: dict) -> dict:
    devs_regs_cols = [
        "квартиры_тыс_шт", "площадь_тыс_м²",
        "доля_1комн_%", "доля_2комн_%", "доля_3комн_%", "доля_4+комн_%",
    ]
    per_dev_num_cols = [
        "Все_количество_шт", "Все_площадь_тыс_м²",
        "1комн_количество_шт", "1комн_площадь_тыс_м²",
        "2комн_количество_шт", "2комн_площадь_тыс_м²",
        "3комн_количество_шт", "3комн_площадь_тыс_м²",
        "4+комн_количество_шт", "4+комн_площадь_тыс_м²",
    ]
    out = {
        "apartments": _kvart_df(list(payload.get("apartments", [])), ["количество_шт", "площадь_тыс_м²"]),
        "distribution": _kvart_df(list(payload.get("distribution", [])), ["доля"]),
        "developers": _kvart_df(list(payload.get("developers", [])), devs_regs_cols),
        "regions": _kvart_df(list(payload.get("regions", [])), devs_regs_cols),
        "apartments_per_dev": _kvart_df(list(payload.get("apartments_per_dev", [])), per_dev_num_cols),
        "report_date": str(payload.get("report_date") or ""),
        "regions_available": list(payload.get("regions_available") or []),
    }
    for key in ("apartments", "developers", "regions"):
        frame = out[key]
        required = {"api_verified", "apartments_count_exact", "apartments_area_thousand_m2_exact"}
        if required <= set(frame.columns):
            confirmed = frame["api_verified"].eq(True)
            counts = pd.to_numeric(frame["apartments_count_exact"], errors="coerce")
            areas = pd.to_numeric(frame["apartments_area_thousand_m2_exact"], errors="coerce")
            valid = confirmed & counts.ge(0) & counts.mod(1).eq(0) & areas.ge(0) & areas.lt(float("inf"))
            count_column = "количество_шт_num" if key == "apartments" else "квартиры_тыс_шт_num"
            frame.loc[valid, count_column] = counts[valid] / (1 if key == "apartments" else 1000)
            frame.loc[valid, "площадь_тыс_м²_num"] = areas[valid]
            for room in ("1комн", "2комн", "3комн", "4+комн"):
                field = "доля_" + room + "_%"
                if field + "_exact" in frame:
                    shares = pd.to_numeric(frame[field + "_exact"], errors="coerce")
                    measured = valid & shares.between(0, 100)
                    frame.loc[measured, field + "_num"] = shares[measured]
    # Older verified API snapshots already contain exact per-developer totals.
    # Join those by the exact site identity; never turn a display bound into a
    # fabricated midpoint when its exact source value is absent.
    details, developers = out["apartments_per_dev"], out["developers"]
    join_columns = ["region_key", "наименование"]
    exact_columns = ["Все_количество_шт_num", "Все_площадь_тыс_м²_num"]
    if set(join_columns + exact_columns + ["api_verified"]) <= set(details.columns) and set(join_columns) <= set(developers.columns):
        confirmed = details[details.api_verified.eq(True) & ~details.duplicated(join_columns, keep=False)].set_index(join_columns)
        for index, row in developers.iterrows():
            identity = tuple(row[column] for column in join_columns)
            if identity not in confirmed.index:
                continue
            exact = confirmed.loc[identity]
            count, area = exact[exact_columns[0]], exact[exact_columns[1]]
            if pd.notna(count) and pd.notna(area) and count > 0 and area > 0:
                developers.at[index, "квартиры_тыс_шт_num"] = count / 1000
                developers.at[index, "площадь_тыс_м²_num"] = area
                for room in ("1комн", "2комн", "3комн", "4+комн"):
                    room_count = exact.get(room + "_количество_шт_num")
                    if pd.notna(room_count) and room_count >= 0:
                        developers.at[index, "доля_" + room + "_%_num"] = room_count / count * 100
    if not out["regions_available"]:
        region_keys: list[str] = []
        for key in ("apartments", "distribution", "developers", "regions", "apartments_per_dev"):
            frame = out[key]
            if isinstance(frame, pd.DataFrame) and "region_key" in frame.columns:
                for rk in frame["region_key"].dropna().astype(str):
                    if rk and rk not in region_keys:
                        region_keys.append(rk)
        out["regions_available"] = region_keys
    if not out["report_date"]:
        for key in ("apartments", "distribution", "developers", "regions", "apartments_per_dev"):
            frame = out[key]
            if isinstance(frame, pd.DataFrame) and "report_date" in frame.columns and not frame.empty:
                out["report_date"] = str(frame["report_date"].dropna().astype(str).iloc[0])
                break
    return out


def _kvart_name_looks_like_region(name: object) -> bool:
    s = str(name or "").strip().casefold()
    return bool(s) and any(marker in f" {s}" for marker in KVART_REGION_NAME_MARKERS)


def _kvart_developers_look_like_regions(frame: pd.DataFrame) -> bool:
    if frame is None or frame.empty or "наименование" not in frame.columns:
        return False
    names = frame["наименование"].dropna().astype(str).head(12).tolist()
    if len(names) < 3:
        return False
    hits = sum(1 for name in names if _kvart_name_looks_like_region(name))
    return hits >= max(3, len(names) // 2)


def _kvart_payload_is_valid(payload: dict) -> bool:
    if not isinstance(payload, dict):
        return False
    devs = payload.get("developers")
    regions_available = set(map(str, payload.get("regions_available") or []))
    if not isinstance(devs, pd.DataFrame) or devs.empty:
        return False
    if {"rf", "msk"} - regions_available:
        return False
    if "region_key" not in devs.columns:
        return False
    msk_devs = devs[devs["region_key"].astype(str) == "msk"]
    if msk_devs.empty or _kvart_developers_look_like_regions(msk_devs):
        return False
    return True


def _load_kvartirografia_json(path: Path) -> dict:
    import json
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return _kvart_empty()
    if not isinstance(data, list):
        return _kvart_empty()

    payload = {
        "apartments": [],
        "distribution": [],
        "developers": [],
        "regions": [],
        "apartments_per_dev": [],
        "report_date": "",
        "regions_available": [],
    }
    for item in data:
        if not isinstance(item, dict):
            continue
        rk = str(item.get("region_key") or "")
        if rk and rk not in payload["regions_available"]:
            payload["regions_available"].append(rk)
        if not payload["report_date"]:
            payload["report_date"] = item.get("report_date", "")
        for key in ("apartments", "distribution", "developers", "regions"):
            for row in item.get(key, []) or []:
                if isinstance(row, dict):
                    payload[key].append({"region_key": rk, **row})
        for pd_item in item.get("apartments_per_dev", []) or []:
            if not isinstance(pd_item, dict):
                continue
            apt = pd_item.get("apartments", {}) or {}
            payload["apartments_per_dev"].append({
                "region_key": rk,
                "наименование": pd_item.get("наименование", ""),
                "monitoring_name": pd_item.get("monitoring_name", ""),
                "source_id": pd_item.get("source_id", ""),
                "api_verified": pd_item.get("api_verified") is True,
                "Все_количество_шт": (apt.get("all") or {}).get("count", ""),
                "Все_площадь_тыс_м²": (apt.get("all") or {}).get("area", ""),
                "1комн_количество_шт": (apt.get("ONE") or {}).get("count", ""),
                "1комн_площадь_тыс_м²": (apt.get("ONE") or {}).get("area", ""),
                "2комн_количество_шт": (apt.get("TWO") or {}).get("count", ""),
                "2комн_площадь_тыс_м²": (apt.get("TWO") or {}).get("area", ""),
                "3комн_количество_шт": (apt.get("THREE") or {}).get("count", ""),
                "3комн_площадь_тыс_м²": (apt.get("THREE") or {}).get("area", ""),
                "4+комн_количество_шт": (apt.get("FOUR") or {}).get("count", ""),
                "4+комн_площадь_тыс_м²": (apt.get("FOUR") or {}).get("area", ""),
            })
    return _kvart_normalize_frames(payload)


def _load_kvartirografia_xlsx(path: Path) -> dict:
    payload = {
        "apartments": [],
        "distribution": [],
        "developers": [],
        "regions": [],
        "apartments_per_dev": [],
        "report_date": "",
        "regions_available": [],
    }
    try:
        sheet_names = _excel_sheet_names(path)
    except Exception:  # noqa: BLE001
        return _kvart_empty()
    for sheet in ("apartments", "distribution", "developers", "regions", "apartments_per_dev"):
        if sheet not in sheet_names:
            continue
        try:
            df = pd.read_excel(path, sheet_name=sheet)
        except Exception:  # noqa: BLE001
            continue
        if sheet == "apartments_per_dev" and "источник_имя_monitoring" in df.columns:
            df = df.rename(columns={"источник_имя_monitoring": "monitoring_name"})
        rows = df.where(pd.notna(df), "").to_dict("records")
        payload[sheet] = rows
        if "region_key" in df.columns:
            for rk in df["region_key"].dropna().astype(str):
                if rk and rk not in payload["regions_available"]:
                    payload["regions_available"].append(rk)
        if not payload["report_date"] and "report_date" in df.columns and not df.empty:
            payload["report_date"] = str(df["report_date"].dropna().astype(str).iloc[0])
    return _kvart_normalize_frames(payload)


def _load_kvartirografia_file(path: Path) -> dict:
    if path.suffix.lower() == ".xlsx":
        return _load_kvartirografia_xlsx(path)
    return _load_kvartirografia_json(path)


def _normalize_developer_name(name: str) -> str:
    from pipeline.dev_name_utils import normalize_developer_name
    return normalize_developer_name(name)


def _erz_name_col(df: pd.DataFrame) -> str | None:
    return next((c for c in df.columns if "Наименование" in str(c)), None)


def _erz_has_commissioned_col(df: pd.DataFrame) -> bool:
    return _erz_commissioned_area_col(df) is not None


def _erz_commissioned_area_col(df: pd.DataFrame) -> str | None:
    """Exact area metric: counts of buildings and time-specific metrics differ."""
    for col in df.columns:
        label = re.sub(r"\s+", " ", str(col).replace("\xa0", " ")).strip().casefold()
        if label in {"введено, м²", "введено, м2"}:
            return col
    return None


def _erz_nakopl_valid(df: pd.DataFrame | None) -> bool:
    if not isinstance(df, pd.DataFrame) or df.empty:
        return False
    area_col, name_col = _erz_commissioned_area_col(df), _erz_name_col(df)
    if area_col is None or name_col is None:
        return False
    values = pd.to_numeric(df[area_col].astype(str).str.replace(r"\s+", "", regex=True)
                           .str.replace(",", ".", regex=False), errors="coerce")
    names = df[name_col]
    return bool(values.notna().all() and values.ge(0).all() and values.lt(float("inf")).all()
                and names.notna().all() and names.astype(str).str.strip().ne("").all())


def _erz_nakopl_source_matches(source: object, region: str) -> bool:
    if not isinstance(source, str):
        return False
    name = source.replace("\\", "/").rsplit("/", 1)[-1]
    return re.fullmatch(rf"top_nakopl_vvod_{region}_[0-9]{{8}}\.xlsx", name) is not None


def _refresh_erz_all_developers(result: dict) -> None:
    names = set(map(str, result.get("all_developers", []) or []))
    for value in result.values():
        if not isinstance(value, dict):
            continue
        for frame in value.values():
            if not isinstance(frame, pd.DataFrame) or frame.empty:
                continue
            name_col = _erz_name_col(frame)
            if not name_col:
                continue
            for raw in frame[name_col].dropna().unique():
                name = str(raw).strip()
                if name:
                    names.add(name)
    result["all_developers"] = sorted(names)


def _parse_rasprod_number(value) -> float | None:
    """Парсит «119 346 тыс. м²» → 119346; «31%» → 31; «34 105 939» → 34105939."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    s = str(value).strip().replace("\xa0", " ")
    if not s or s in ("-", "—", "nan"):
        return None
    # Убираем единицы измерения
    for unit in ["тыс. м²", "млн руб", "тыс. шт", "руб.", "руб", "%", "тыс."]:
        s = s.replace(unit, "")
    s = s.strip().replace(" ", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _to_float(v) -> float:
    """«2 185 178» / «6,8» / «<1» / NaN → float (NaN если не парсится)."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return float("nan")
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace("\xa0", "").replace(" ", "").replace(",", ".").strip()
    s = s.lstrip("<>").strip()
    try:
        return float(s)
    except ValueError:
        return float("nan")


def _extract_year(v) -> int | None:
    """Достаёт год из ячейки-заголовка, в т.ч. со сноской («20221)» → 2022)."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, (int, float)) and not pd.isna(v):
        y = int(v)
        return y if 2000 <= y <= 2030 else None
    import re as _re
    m = _re.search(r"(20\d{2})", str(v))
    if m:
        y = int(m.group(1))
        return y if 2000 <= y <= 2030 else None
    return None


def _year_rows(df: pd.DataFrame, ycol: int, lo: int = 2011, hi: int = 2026,
               start: int = 0, stop: int | None = None) -> list[int]:
    """Индексы строк, где df[ycol] — целый год в [lo, hi]. Для split-блоков
    в одном листе (нежилая: №1 и №3) ограничиваем диапазоном [start, stop)."""
    out = []
    stop = len(df) if stop is None else stop
    for i in range(start, stop):
        y = _to_float(df.iat[i, ycol])
        if not pd.isna(y) and lo <= int(y) <= hi and float(int(y)) == y:
            out.append(i)
    return out


def _emiss_period_from_label(value: object) -> tuple[str, int | None]:
    if value is None or pd.isna(value):
        return "year", 12
    s = str(value).strip().lower().replace("–", "-").replace("—", "-")
    if not s:
        return "year", 12
    month_by_name = {name: i + 1 for i, name in enumerate(MONTH_NAMES_RU)}
    quarter_by_name = {
        "i квартал": 3,
        "ii квартал": 6,
        "iii квартал": 9,
        "iv квартал": 12,
    }
    if s in quarter_by_name:
        return "quarter", quarter_by_name[s]
    if "-" in s:
        tail = s.split("-")[-1].strip()
        month = month_by_name.get(tail)
        return ("year" if month == 12 else "ytd"), month
    month = month_by_name.get(s)
    if month is not None:
        return "month", month
    return "year", 12


def _emiss_region_name(value: object) -> str | None:
    s = "" if value is None or pd.isna(value) else str(value).strip().lower()
    if "российская федерация" in s:
        return "РФ"
    if "москва" in s:
        return "Москва"
    return None


def _parse_emiss_34118_periods_file(path: Path) -> pd.DataFrame:
    """Parse one EMISS 34118 xls into rows by region/year/month/category."""
    try:
        df = pd.read_excel(path, sheet_name="Данные", header=None)
    except Exception:  # noqa: BLE001
        return pd.DataFrame()
    yrow = None
    for i in range(min(6, len(df))):
        yrs = sum(1 for j in range(df.shape[1])
                  if _extract_year(df.iat[i, j]) is not None)
        if yrs >= 2:
            yrow = i
            break
    if yrow is None:
        return pd.DataFrame()

    period_row = yrow + 1 if yrow + 1 < len(df) else None
    col_meta: dict[int, tuple[int, str, int | None]] = {}
    last_year = None
    for j in range(df.shape[1]):
        year = _extract_year(df.iat[yrow, j])
        if year is not None:
            last_year = year
        if last_year is None:
            continue
        period_raw = df.iat[period_row, j] if period_row is not None else ""
        period_type, month = _emiss_period_from_label(period_raw)
        if month is None:
            continue
        col_meta[j] = (last_year, period_type, month)

    from pipeline.commissioning_categories import EMISS_CATEGORIES, emiss_category
    from decimal import Decimal
    records = {}
    for i in range(yrow + 1, len(df)):
        region = _emiss_region_name(df.iat[i, 0])
        if region is None:
            continue
        metric = emiss_category(df.iat[i, 1])
        if metric is None:
            continue
        for j, (year, period_type, month) in col_meta.items():
            val = _to_float(df.iat[i, j])
            if pd.isna(val):
                continue
            if not math.isfinite(val) or val < 0:
                raise ValueError("34118 contains an invalid measured value")
            key = (region, year, month, period_type)
            row = records.setdefault(key, {"region": region, "year": year, "month": month,
                "quarter": (month - 1) // 3 + 1, "period_type": period_type, "source_file": path.name})
            if metric in row:
                raise ValueError("34118 has ambiguous duplicate measurements for " + metric)
            row[metric] = val / 1000.0
            row[metric + "_source_file"] = path.name
            row[metric + "_source_label"] = str(df.iat[i, 1])
            row[metric + "_source_row"] = i + 1
            row[metric + "_source_column"] = j + 1
            literal = str(df.iat[i, j]).replace("\xa0", "").replace(" ", "").replace(",", ".")
            row[metric + "_source_precision_million"] = float(Decimal(10) ** Decimal(literal).as_tuple().exponent) / 1000
    if not records:
        return pd.DataFrame()
    out = pd.DataFrame(records.values())
    for metric in EMISS_CATEGORIES:
        for suffix in ("", "_source_file", "_source_label", "_source_row", "_source_column", "_source_precision_million"):
            if metric + suffix not in out:
                out[metric + suffix] = float("nan")
    return out.sort_values(["region", "year", "month", "period_type"]).reset_index(drop=True)



def _parse_emiss_34118_file(path: Path) -> dict:
    """Парсит один ЕМИСС-34118 .xls → {year: {'МКД': млн м², 'ИЖС': млн м²}} для РФ.

    Совместимый годовой срез явно подписанных категорий РФ.
    МКД берётся только из явной многоквартирной категории, ИЖС — из
    категории всех домов населения без сельского подмножества и общего ввода.
    Значения тыс. м² → млн (÷1000).
    """
    periods = _parse_emiss_34118_periods_file(path)
    if periods.empty:
        return {}
    annual = periods[
        (periods["region"] == "РФ")
        &
        ((periods["period_type"] == "year") | (periods["period_type"] == "ytd"))
        & (periods["month"] == 12)
    ].copy()
    if annual.empty:
        return {}
    out: dict[int, dict] = {}
    for _, row in annual.sort_values(["year", "source_file"]).iterrows():
        out[int(row["year"])] = {
            "МКД": row.get("МКД", float("nan")),
            "ИЖС": row.get("ИЖС", float("nan")),
        }
    return out


def monitoring_by_year(
    rv: pd.DataFrame,
    *,
    gruppirovka: str | None = None,
    istochnik: list[str] | None = None,
    gk: str | None = None,
    value_col: str = "Общая площадь",
    year_from: int = 2011,
    year_to: int = 2026,
) -> pd.DataFrame:
    """Σ выбранной площади (млн м²) Реестра РВ по «Год ввода по Мосстату».

    Фильтры: gruppirovka (Жилье/Нежилье), istochnik (список «Источник
    финансирования»), gk (точное «Группа компаний»). Возвращает
    DataFrame[year, value] за [year_from, year_to].
    """
    if rv is None or rv.empty:
        return pd.DataFrame(columns=["year", "value"])
    df = rv
    if gruppirovka is not None and "Группировка" in df.columns:
        df = df[df["Группировка"] == gruppirovka]
    if istochnik is not None and "Источник финансирования" in df.columns:
        df = df[df["Источник финансирования"].isin(istochnik)]
    if gk is not None and "Группа компаний" in df.columns:
        df = df[df["Группа компаний"].astype(str).str.strip() == gk]
    if df.empty or "Год ввода по Мосстату" not in df.columns:
        return pd.DataFrame(columns=["year", "value"])
    if value_col not in df.columns:
        return pd.DataFrame(columns=["year", "value"])
    y = pd.to_numeric(df["Год ввода по Мосстату"], errors="coerce")
    area = pd.to_numeric(df[value_col], errors="coerce").fillna(0.0)
    g = (
        pd.DataFrame({"year": y, "area": area})
        .dropna(subset=["year"])
        .assign(year=lambda d: d["year"].astype(int))
        .query("@year_from <= year <= @year_to")
        .groupby("year", as_index=False)["area"].sum()
    )
    g["value"] = g["area"] / 1e6  # м² → млн м²
    return g[["year", "value"]]


class DataAccess:
    """One read context; no process-global path or mode mutation."""

    def __init__(self, context: DataContext | None = None):
        self.context = context or DataContext.from_environment()
        self.PROJECT_ROOT = self.context.root
        self.DOWNLOADS_DIR = self.context.downloads
        self.DATA_PROCESSED = self.PROJECT_ROOT / "data/processed"
        self.DATA_DERIVED = self.PROJECT_ROOT / "data/derived"
        self.DATA_MARTS_REALTY = self.PROJECT_ROOT / "data/marts/realty"
        raw = self.PROJECT_ROOT / "data/raw/realty"
        self.KVART_PATHS = [raw / "nashdom", self.PROJECT_ROOT / "nashdom"]
        self.MONITORING_PATHS = list(self.KVART_PATHS)
        self.RASPROD_PATHS = list(self.KVART_PATHS)
        self.CONSTRUCTION_OPERATIONAL_PATHS = list(self.KVART_PATHS)
        self.ERZRF_PATHS = [raw / "erzrf", self.PROJECT_ROOT / "erzrf", self.PROJECT_ROOT / "nashdom"]
        self.ESCROW_PATHS = [raw / "escrow_manual", self.PROJECT_ROOT / "escrow_manual"]
        self.VVOD_PATHS = [raw / "vvod", self.PROJECT_ROOT / "vvod"]
        self._REALTY_MART_MANIFEST_CACHE = {}
        self._directory_cache = {}
        self.issues: list[tuple[str, str]] = []

    def _report_issue(self, level: str, message: str) -> None:
        self.issues.append((level, message))

    def _realty_marts_enabled(self) -> bool:
        return self.context.use_marts


    def _realty_marts_required(self) -> bool:
        return self.context.require_marts


    def _raw_files(self, paths: list[Path], patterns: list[str], *, recursive: bool = False) -> list[Path]:
        """Index only active source directories; archives never join live selection.

        Directory metadata detects additions/removals. Existing file metadata is
        checked by data_version/freshness, so overwrites are visible immediately.
        Unchanged directories reuse their listing, not a global recursive glob.
        """
        files: set[Path] = set()
        excluded = {"_archive", "archive", "archives", "__pycache__", ".git"}
        for base in paths:
            pending = [Path(base)]
            while pending:
                directory = pending.pop()
                signature = file_signature(directory)
                if signature[1] is None:
                    continue
                cached = self._directory_cache.get(directory)
                if cached is None or cached[0] != signature:
                    try:
                        with os.scandir(directory) as iterator:
                            entries = [(Path(entry.path), entry.is_dir(follow_symlinks=False),
                                        entry.is_file(follow_symlinks=False)) for entry in iterator]
                    except FileNotFoundError:
                        continue
                    cached = (signature, entries)
                    self._directory_cache[directory] = cached
                for path, is_dir, is_file in cached[1]:
                    if recursive and is_dir and path.name.casefold() not in excluded:
                        pending.append(path)
                    if is_file and any(fnmatch.fnmatch(path.name, pattern) for pattern in patterns):
                        files.add(path)
        return sorted(files)

    def source_files(self, mart: str) -> list[Path]:
        """The single source registry used by loaders, UI versions and mart builds."""
        if mart == "kvartirografia":
            return self._raw_files(self.KVART_PATHS, ["kvartirografia_*.json", "kvartirografia_*.xlsx"])
        if mart in {"monitoring_2_0", "monitoring_2011_2026_static", "monitoring_operational_history", "monitoring_annual_ihs", "commissioning_forecasts"}:
            return self._raw_files(self.MONITORING_PATHS, ["monitoring_2_0_*.xlsx"])
        if mart == "erzrf_top":
            return self._raw_files(self.ERZRF_PATHS, ["top_*.xlsx", "TOP_EXCEL*.xlsx", "top_developers_*.json"], recursive=True)
        if mart == "erzrf_cards":
            return self._raw_files(self.ERZRF_PATHS, ["cards_*.xlsx"], recursive=True)
        if mart == "escrow_manual":
            return self._raw_files(self.ESCROW_PATHS, ["*.xlsx"])
        if mart == "rasprodannost":
            return self._raw_files(self.RASPROD_PATHS, ["rasprodannost_*.xlsx"])
        if mart == "construction_operational":
            return (
                self._raw_files(self.CONSTRUCTION_OPERATIONAL_PATHS,
                                ["construction_operational_*.json"])
                + self._raw_files(self.MONITORING_PATHS, ["monitoring_2_0_*.xlsx"])
                + self._raw_files(
                    [self._vvod_dir()] if self._vvod_dir() is not None else [],
                    ["static_vvod_rs_*.xlsx"],
                )
            )
        if mart == "construction_history":
            return self._raw_files(self.CONSTRUCTION_OPERATIONAL_PATHS, ["construction_history.json"])
        if mart == "vvod_static":
            # These loaders intentionally choose the first existing VVOD root.
            # Registry/freshness must describe that same input selection, not a
            # union with the unused compatibility directory.
            base = self._vvod_dir()
            return self._raw_files([base], ["*.xls*", "*.txt"]) if base is not None else []
        if mart in {"emiss_34118", "emiss_34118_periods"}:
            base = self._vvod_dir()
            return self._raw_files([base] if base is not None else [], ["emiss_34118_base.xls"]) + self._raw_files(
                [self.DOWNLOADS_DIR], ["*Введено в действие общей площади жилых домов*.xls*"])
        raise KeyError(f"Unknown source family: {mart}")

    def data_version(self, loader: str, *args) -> tuple:
        """Cache key for exactly the source family; no pickle/Excel reads."""
        if loader == "load_indicator":
            inputs = [self.DATA_PROCESSED / f"{args[0]}.pkl"]
        elif loader == "load_ipc":
            inputs = [self.DATA_PROCESSED / "ipc.pkl"]
        elif loader in {"load_salary", "load_national_accounts", "_load_derived"}:
            names = {"load_salary": ["avg_salary"], "load_national_accounts": NA_INDICATORS,
                     "_load_derived": []}[loader]
            inputs = [self.DATA_PROCESSED / f"{name}.pkl" for name in names]
            inputs += self._raw_files([self.DATA_DERIVED], ["*.csv"])
        else:
            mart = loader.removeprefix("load_")
            inputs = self.source_files(mart)
            if mart not in {"emiss_34118_periods", "monitoring_2011_2026_static", "monitoring_operational_history", "monitoring_annual_ihs", "commissioning_forecasts"}:
                inputs += [self.DATA_MARTS_REALTY / "manifest.json", self.DATA_MARTS_REALTY / f"{mart}.pkl"]
        return tuple(file_signature(path) for path in sorted(set(inputs)))


    def _realty_mart_manifest(self, required: bool = False) -> dict | None:
        manifest_path = self.DATA_MARTS_REALTY / "manifest.json"
        if not manifest_path.exists():
            if required:
                raise FileNotFoundError(f"missing realty mart manifest: {manifest_path}")
            return None
        try:
            cache_key = str(manifest_path.resolve())
            stat_key = file_signature(manifest_path)
            cached = self._REALTY_MART_MANIFEST_CACHE.get(cache_key)
            if cached and cached[0] == stat_key:
                return cached[1]
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            if required:
                raise RuntimeError(f"cannot load realty mart manifest: {exc}") from exc
            return None
        marts = manifest.get("marts") if isinstance(manifest, dict) else None
        if not isinstance(marts, dict):
            if required:
                raise RuntimeError("invalid realty mart manifest: missing marts object")
            return None
        self._REALTY_MART_MANIFEST_CACHE[cache_key] = (stat_key, manifest)
        return manifest


    def _realty_mart_manifest_entry(self, name: str, *, required: bool = False) -> dict | None:
        manifest = self._realty_mart_manifest(required=required)
        if manifest is None:
            return None
        marts = manifest["marts"]
        entry = marts.get(name)
        if not isinstance(entry, dict):
            if required:
                raise KeyError(f"missing realty mart manifest entry: {name}")
            return None
        return entry if isinstance(entry, dict) else None


    def latest_realty_mart_source_date(self, name: str) -> str:
        """Return DD.MM.YYYY for the latest source recorded in the realty mart manifest."""
        entry = self._realty_mart_manifest_entry(name)
        if not entry:
            return ""
        latest = None
        for source in entry.get("sources") or []:
            if not isinstance(source, dict):
                continue
            ts = pd.to_datetime(source.get("mtime"), errors="coerce")
            if pd.isna(ts):
                continue
            if latest is None or ts > latest:
                latest = ts
        return latest.strftime("%d.%m.%Y") if latest is not None else ""


    def latest_raw_source_date(self, *patterns: str, base: Path | None = None) -> str:
        """Return DD.MM.YYYY for the newest raw realty file matching any pattern."""
        from datetime import datetime as _dt

        root = base or self.PROJECT_ROOT / "data" / "raw" / "realty"
        if not root.exists():
            return ""
        files = self._raw_files([root], list(patterns), recursive=True)
        if not files:
            return ""
        latest = max(files, key=lambda p: p.stat().st_mtime)
        return _dt.fromtimestamp(latest.stat().st_mtime).strftime("%d.%m.%Y")


    def _load_realty_mart(self, name: str, raw_files: list[Path] | Callable[[], list[Path]] | None):
        """Read a prebuilt realty mart when it is present and not older than raw."""
        required = self._realty_marts_required()
        if not self._realty_marts_enabled():
            if required:
                raise RuntimeError("realty marts are required but disabled")
            return None
        path = self.DATA_MARTS_REALTY / f"{name}.pkl"
        if not path.exists():
            if required:
                raise FileNotFoundError(f"missing realty mart: {path}")
            return None
        try:
            manifest_entry = self._realty_mart_manifest_entry(name, required=required)
            if manifest_entry is None:
                return None
            if manifest_entry and manifest_entry.get("error"):
                if required:
                    raise RuntimeError(f"manifest marks realty mart as error: {name}")
                return None
            mart_mtime = path.stat().st_mtime
            live_raw_files = raw_files() if callable(raw_files) else raw_files
            stale = any(p.exists() and p.stat().st_mtime > mart_mtime for p in live_raw_files or [])
            recorded = manifest_entry.get("sources")
            if isinstance(recorded, list) and live_raw_files is not None:
                recorded_paths = {str((self.PROJECT_ROOT / item["path"]).resolve()): item
                                  for item in recorded if isinstance(item, dict) and item.get("path")}
                actual_paths = {str(path.resolve()): path for path in live_raw_files}
                stale |= set(recorded_paths) != set(actual_paths)
                for key in recorded_paths.keys() & actual_paths.keys():
                    actual, previous = actual_paths[key].stat(), recorded_paths[key]
                    stale |= previous.get("size_bytes", actual.st_size) != actual.st_size
                    if "mtime_ns" in previous:
                        stale |= previous["mtime_ns"] != actual.st_mtime_ns
            if stale:
                if required:
                    raise RuntimeError(f"stale realty mart: {name}")
                return None
            return pd.read_pickle(path)
        except Exception as exc:  # noqa: BLE001
            if required:
                raise RuntimeError(f"cannot load realty mart {name}: {exc}") from exc
            return None


    def load_indicator(self, indicator_id: str) -> pd.DataFrame:
        """Универсальный загрузчик витрины по id из реестра."""
        path = self.DATA_PROCESSED / f"{indicator_id}.pkl"
        if not path.exists():
            return pd.DataFrame()
        return pd.read_pickle(path)


    def _load_derived(self) -> pd.DataFrame:
        """Производные committed-витрины (CSV в data/derived/), не обновляемые ETL.

        Сейчас тут:
        - vds_msk_value_2011_2015.csv — ВДС Москвы в рублях за 2011-2015 (ВРП × доля);
        - salary_2011_2012.csv — годовая зарплата Москвы/РФ за 2011-2012 (ручные данные).
        """
        if not self.DATA_DERIVED.exists():
            return pd.DataFrame()
        frames: list[pd.DataFrame] = []
        for csv in sorted(self.DATA_DERIVED.glob("*.csv")):
            df = pd.read_csv(csv)
            if "loaded_at" in df.columns:
                df["loaded_at"] = pd.to_datetime(df["loaded_at"], errors="coerce")
            frames.append(df)
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


    def load_salary(self) -> pd.DataFrame:
        df = self.load_indicator("avg_salary")
        derived = self._load_derived()
        if not derived.empty:
            extra = derived[derived["indicator_id"] == "avg_salary"]
            if not extra.empty:
                df = pd.concat([df, extra], ignore_index=True)
        if df.empty:
            return df
        # Derived-CSV нацсчётов оставляет month/quarter пустыми → колонка
        # становится float; возвращаем целочисленный тип (квартал используется
        # как индекс в подписях на странице ЗП).
        for col in ("month", "quarter"):
            df[col] = df[col].astype("Int64")
        return _add_january_ytd(df)


    def load_ipc(self) -> pd.DataFrame:
        return self.load_indicator("ipc")


    def load_national_accounts(self) -> pd.DataFrame:
        """Объединённая витрина национальных счётов (ВВП/ВРП/ВДС, Москва + РФ)."""
        frames = [self.load_indicator(i) for i in NA_INDICATORS]
        derived = self._load_derived()
        if not derived.empty:
            frames.append(derived[derived["section"] == "national_accounts"])
        frames = [f for f in frames if not f.empty]
        if not frames:
            return pd.DataFrame()
        return pd.concat(frames, ignore_index=True)


    def load_kvartirografia(self) -> dict:
        """Загружает свежий kvartirografia_<date>.json.

        Возвращает dict с ключами:
          'apartments' / 'distribution' / 'developers' / 'regions' — DataFrames
          'report_date': str (DD.MM.YYYY)
          'regions_available': list[str] — ['rf', 'msk'] обычно

        Каждый DataFrame имеет колонку `region_key`. Числовые значения
        преобразованы из строк («2 439 665» → 2439665.0) в колонки с суффиксом `_num`.
        Оригинальные строковые колонки сохраняются для отображения «как на сайте».
        """
        raw_files = lambda: self._raw_files(self.KVART_PATHS, ["kvartirografia_*.json", "kvartirografia_*.xlsx"])
        mart = self._load_realty_mart("kvartirografia", raw_files)
        if mart is not None and _kvart_payload_is_valid(mart):
            return mart
        files = sorted(raw_files(), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in files:
            payload = _load_kvartirografia_file(path)
            if _kvart_payload_is_valid(payload):
                return payload
        return _kvart_empty()


    def load_monitoring_2_0(self, *, source_path: Path | None = None, include_provenance: bool = False) -> dict:
        """Загружает свежий monitoring_2_0_<date>.xlsx (Google Sheets export).

        Листы:
          «Реестр ОКС»  — объекты в строительстве
          «Реестр РВ»   — введённые объекты, все строки листа
          исторические RV-листы — только самостоятельные строки, без копий
          или однозначно исправленных версий текущего «Реестр РВ»

        Возвращает:
          'rv': DataFrame реестра РВ
          'oks': DataFrame реестра ОКС
          'developers': sorted list[str] — уникальные «Группа компаний» из всех листов
          'min_year' / 'max_year': диапазон годов ввода
        """
        raw_files = lambda: self._raw_files(self.MONITORING_PATHS, ["monitoring_2_0_*.xlsx"])
        if source_path is None and not include_provenance:
            mart = self._load_realty_mart("monitoring_2_0", raw_files)
            if mart is not None:
                return mart
        files = [Path(source_path).resolve()] if source_path is not None else raw_files()
        if not files:
            return {
                "rv": pd.DataFrame(),
                "oks": pd.DataFrame(),
                "developers": [],
                "min_year": None,
                "max_year": None,
            }
        latest = max(files, key=lambda p: p.stat().st_mtime)

        source_hash = file_sha256(latest) if include_provenance else None

        def add_provenance(frame: pd.DataFrame, sheet: str) -> None:
            # Row/sheet identity remains available in canonical marts too.
            frame["source_sheet"] = sheet
            frame["source_row"] = range(2, len(frame) + 2)
            frame["source_file"] = latest.name
            if include_provenance:
                frame["source_file_sha256"] = source_hash
                frame["source_record_id"] = [source_record_id(source_hash, sheet, row)
                                             for row in frame["source_row"]]

        with pd.ExcelFile(latest) as xl:
            sheet_names = xl.sheet_names
        rv = pd.read_excel(latest, sheet_name="Реестр РВ")
        oks = pd.read_excel(latest, sheet_name="Реестр ОКС")
        add_provenance(rv, "Реестр РВ")
        add_provenance(oks, "Реестр ОКС")
        rv["source_sheet"] = "Реестр РВ"

        # Current rows are the reference before year/company filters. A stale
        # historical copy must not resurrect a primary row excluded later.
        from pipeline.monitoring_registry import select_rv_supplements
        supplements = []
        for sheet in sheet_names:
            if sheet in ("Реестр ОКС", "Реестр РВ"):
                continue
            old = pd.read_excel(latest, sheet_name=sheet)
            if not {"Год ввода по Мосстату", "Общая площадь", "Группа компаний"} <= set(old.columns):
                continue
            add_provenance(old, sheet)
            supplements.append((sheet, old))
        admitted, rv_matching = select_rv_supplements(rv, supplements)
        rv = pd.concat(admitted, ignore_index=True)

        rv["Год ввода по Мосстату"] = pd.to_numeric(
            rv["Год ввода по Мосстату"], errors="coerce")
        rv = rv[rv["Год ввода по Мосстату"].notna()].copy()
        if "Группа компаний" in rv.columns:
            rv = rv[~rv["Группа компаний"].astype(str).str.strip().str.lower().eq("false")].copy()

        # Категории площадей:
        # РВ (Отрасли + Группировка) — 4 категории, без изменений:
        #   Жилое = Жилая (Отрасли=Жилые объекты AND Группировка=Жилье)
        #   МОП = Общая - Жилая (Отрасли=Жилые объекты AND Группировка=Жилье)
        #   Нежилое в жилом = Общая (Отрасли=Жилые объекты AND Группировка=Нежилье)
        #     — 1-е этажи МКД, паркинги внутри ЖК
        #   Нежилое отдельное = Общая (Отрасли != Жилые объекты)
        #     — соцобъекты, офисы, отдельно стоящие
        # ОКС (только Назначение, Подтип НЕ используется) — 3 категории,
        # но раскладка в те же 4 столбца, чтобы не ломать схему DataFrame:
        #   Жилое = Жилая (Назначение=Жилье) → category_жилое
        #   МОП = Общая - Жилая (Назначение=Жилье) → category_моп
        #   Нежилое = Общая (Назначение=Нежилье) → category_нежилое_отдельное
        #   category_нежилое_в_жилом всегда 0 (для совместимости).
        def numeric_area(values):
            # Google historical sheets also store numeric areas as text with
            # spaces/NBSP and a comma decimal separator, as the metric parser
            # already accepts. Preserve the established missing/invalid -> 0
            # representation; that zero does not prove a source value of zero.
            normalized = values.map(lambda value: value.replace("\xa0", "").replace(" ", "").replace(",", ".")
                                    if isinstance(value, str) else value)
            return pd.to_numeric(normalized, errors="coerce").fillna(0)

        def categorize_rv(df):
            df = df.copy()
            df["category_жилое"] = 0.0
            df["category_моп"] = 0.0
            df["category_нежилое_в_жилом"] = 0.0
            df["category_нежилое_отдельное"] = 0.0
            if "Общая площадь" not in df.columns:
                return df
            for column in ("Общая площадь", "Жилая площадь"):
                normalized = df[column].map(lambda value: value.replace("\xa0", "").replace(" ", "").replace(",", ".")
                                            if isinstance(value, str) else value)
                values = pd.to_numeric(normalized, errors="coerce")
                df[column + "_measured"] = values.notna() & values.ge(0) & values.lt(float("inf"))
                df[column] = numeric_area(df[column])
            is_zh_otrasl = df.get("Отрасли", "") == "Жилые объекты"
            is_zh_grp = df.get("Группировка", "") == "Жилье"
            is_nzh_grp = df.get("Группировка", "") == "Нежилье"
            # Жилое + МОП (только в жилых отраслях и жилой группировке)
            mask_zh = is_zh_otrasl & is_zh_grp
            df.loc[mask_zh, "category_жилое"] = df.loc[mask_zh, "Жилая площадь"]
            df.loc[mask_zh, "category_моп"] = (
                df.loc[mask_zh, "Общая площадь"] - df.loc[mask_zh, "Жилая площадь"]
            ).clip(lower=0)
            # Нежилое в жилом (1-е этажи, паркинги в ЖК)
            mask_nzh_in_zh = is_zh_otrasl & is_nzh_grp
            df.loc[mask_nzh_in_zh, "category_нежилое_в_жилом"] = df.loc[mask_nzh_in_zh, "Общая площадь"]
            # Нежилое отдельное (отрасли не жилые)
            mask_nzh_alone = ~is_zh_otrasl
            df.loc[mask_nzh_alone, "category_нежилое_отдельное"] = df.loc[mask_nzh_alone, "Общая площадь"]
            return df

        def categorize_oks(df):
            df = df.copy()
            df["category_жилое"] = 0.0
            df["category_моп"] = 0.0
            df["category_нежилое_в_жилом"] = 0.0     # не используется — оставлено для совместимости
            df["category_нежилое_отдельное"] = 0.0   # сюда теперь идёт ВСЁ нежилое
            if "Общая площадь" not in df.columns:
                return df
            df["Общая площадь"] = numeric_area(df["Общая площадь"])
            df["Жилая площадь"] = numeric_area(df["Жилая площадь"])
            naznachenie = df.get("Назначение", "")
            is_zh = naznachenie == "Жилье"
            df.loc[is_zh, "category_жилое"] = df.loc[is_zh, "Жилая площадь"]
            df.loc[is_zh, "category_моп"] = (
                df.loc[is_zh, "Общая площадь"] - df.loc[is_zh, "Жилая площадь"]
            ).clip(lower=0)
            is_nzh = naznachenie == "Нежилье"
            df.loc[is_nzh, "category_нежилое_отдельное"] = df.loc[is_nzh, "Общая площадь"]
            return df

        rv = categorize_rv(rv)
        oks = categorize_oks(oks)

        # Группа компаний может содержать смесь типов — приводим к str
        devs_rv = set(str(x) for x in rv["Группа компаний"].dropna().unique())
        devs_oks = set(str(x) for x in oks["Группа компаний"].dropna().unique())
        developers = sorted(devs_rv | devs_oks)

        years = rv["Год ввода по Мосстату"].dropna()
        min_year = int(years.min()) if not years.empty else None
        max_year = int(years.max()) if not years.empty else None

        if include_provenance and file_sha256(latest) != source_hash:
            raise RuntimeError("Monitoring input changed while parsing")

        return {
            "rv_matching": rv_matching,
            "rv": rv,
            "oks": oks,
            "developers": developers,
            "min_year": min_year,
            "max_year": max_year,
        }


    def _load_erz_nakopl_region(self, region: str) -> tuple[pd.DataFrame, dict]:
        """Read only the export whose collector filename identifies this scope.

        TOP_EXCEL has no scope/period contract. A company's name or registration
        region does not identify the geography of its commissioned floor area.
        """
        metadata = {
            "status": "unavailable",
            "source_scope": region,
            "source_kind": "regional_export",
            "scope_basis": "collector_filename",
            "source": None,
            "reason": "missing_regional_export",
            "metric": "commissioned_floor_area",
            "unit": "m2",
            "period_basis": "collector_filename_only",
            "observation_period": None,
            "period_warning": "Период накопления не подтверждён отдельными метаданными источника",
        }
        files = [
            path for path in self._raw_files(self.ERZRF_PATHS, [f"top_nakopl_vvod_{region}_*.xlsx"])
            if _erz_nakopl_source_matches(path.name, region)
        ]
        if not files:
            return pd.DataFrame(), metadata
        latest = max(files, key=lambda path: path.stat().st_mtime)
        metadata["source"] = latest.as_posix()
        try:
            frame = pd.read_excel(latest)
        except Exception:  # noqa: BLE001
            metadata["reason"] = "unreadable_regional_export"
            return pd.DataFrame(), metadata
        if not _erz_nakopl_valid(frame):
            metadata["reason"] = "invalid_commissioned_table"
            return pd.DataFrame(), metadata
        metadata.update(status="available", reason=None)
        return frame, metadata


    def _apply_erz_nakopl_fallback(self, result: dict) -> dict:
        """Validate regional cumulative input, including marts built before v1.

        The historical fallback synthesized both regional slices from TOP_EXCEL.
        Old marts have no provenance, so their apparently valid frames must be
        replaced from separate regional exports. Versioned unavailable slices stay
        unavailable without reparsing raw files on each mart read.
        """
        nakopl = result.setdefault("nakopl_vvod", {})
        quality = result.get("nakopl_vvod_quality")
        if not isinstance(quality, dict) or quality.get("schema_version") != ERZ_NAKOPL_SCHEMA_VERSION:
            quality = {"schema_version": ERZ_NAKOPL_SCHEMA_VERSION, "regions": {}}
        if not isinstance(quality.get("regions"), dict):
            quality["regions"] = {}
        for region in ("rf", "msk"):
            metadata = quality["regions"].get(region)
            if isinstance(metadata, dict) and metadata.get("source_scope") == region:
                if metadata.get("status") == "unavailable":
                    nakopl[region] = pd.DataFrame()
                    continue
                if (
                    metadata.get("status") == "available"
                    and metadata.get("source_kind") == "regional_export"
                    and metadata.get("scope_basis") == "collector_filename"
                    and _erz_nakopl_source_matches(metadata.get("source"), region)
                    and _erz_nakopl_valid(nakopl.get(region))
                ):
                    continue
            nakopl[region], quality["regions"][region] = self._load_erz_nakopl_region(region)
        result["nakopl_vvod_quality"] = quality
        _refresh_erz_all_developers(result)
        return result


    def load_erzrf_top(self) -> dict:
        """Читает ERZRF TOP-файлы (5 сортировок × 2 региона).

        Файлы ожидаются в data/raw/realty/erzrf/ или ./erzrf/:
          top_obyem_stroitelstva_rf_*.xlsx
          top_obyem_stroitelstva_msk_*.xlsx
          top_obyem_vvoda_rf_*.xlsx
          top_obyem_vvoda_msk_*.xlsx
          top_nakopl_vvod_rf_*.xlsx
          top_nakopl_vvod_msk_*.xlsx
          top_potreb_kachestva_rf_*.xlsx
          top_skorost_rf_*.xlsx

        Возвращает dict[sort_key] → dict[region] → DataFrame.
        Плюс: 'all_developers' — union наименований по всем файлам,
        с нормализованным ключом для матчинга.
        'nakopl_vvod_quality' — версия контракта, источник и доступность по регионам.
        """
        sortings = ["obyem_stroitelstva", "obyem_vvoda", "nakopl_vvod",
                    "potreb_kachestva", "skorost"]
        regions = ["rf", "msk"]
        result: dict = {}
        all_names = set()
        # Доп. структура: per-year файлы obyem_vvoda
        # result['obyem_vvoda_by_year'] = {region: {year: DataFrame}}
        result["obyem_vvoda_by_year"] = {"rf": {}, "msk": {}}
        mart = self._load_realty_mart(
            "erzrf_top",
            lambda: self._raw_files(self.ERZRF_PATHS, ["top_*.xlsx", "TOP_EXCEL*.xlsx", "top_developers_*.json"], recursive=True),
        )
        if mart is not None:
            return self._apply_erz_nakopl_fallback(mart)

        import re as _re
        year_pat = _re.compile(r"_(\d{4})_\d{8}\.xlsx$")

        for sorting in sortings:
            result[sorting] = {}
            if sorting == "nakopl_vvod":
                # The scoped loader below also rejects exports of another rating.
                continue
            for reg in regions:
                files = []
                for base in self.ERZRF_PATHS:
                    if base.exists():
                        files.extend(sorted(base.glob(f"top_{sorting}_{reg}_*.xlsx")))
                if not files:
                    continue
                # Разделяем: per-year (с _YYYY_ в имени) vs обычные
                per_year_files = []
                current_files = []
                for f in files:
                    m = year_pat.search(f.name)
                    if m:
                        per_year_files.append((int(m.group(1)), f))
                    else:
                        current_files.append(f)
                # «Текущий» (без года в имени) — самый свежий по mtime
                if current_files:
                    latest = max(current_files, key=lambda p: p.stat().st_mtime)
                    try:
                        df = pd.read_excel(latest)
                        result[sorting][reg] = df
                        name_col = next((c for c in df.columns
                                         if "Наименование" in str(c)), None)
                        if name_col and sorting != "obyem_vvoda":
                            for v in df[name_col].dropna().unique():
                                all_names.add(str(v).strip())
                    except Exception:  # noqa: BLE001
                        pass
                # Per-year: для каждого года самый свежий
                if sorting == "obyem_vvoda" and per_year_files:
                    by_year: dict[int, list] = {}
                    for year, f in per_year_files:
                        by_year.setdefault(year, []).append(f)
                    for year, year_files in by_year.items():
                        latest_y = max(year_files, key=lambda p: p.stat().st_mtime)
                        try:
                            df = pd.read_excel(latest_y)
                            result["obyem_vvoda_by_year"][reg][year] = df
                        except Exception:  # noqa: BLE001
                            pass

        # The collector downloads annual input only with an explicit year.
        # When both scopes exist, use their newest common year so RF and Moscow
        # cannot silently describe different periods after a damaged/missing
        # file. A single available scope can still be shown on its own.
        annual = result["obyem_vvoda_by_year"]
        nonempty = {region: tables for region, tables in annual.items() if tables}
        current_years: dict[str, int] = {}
        if nonempty:
            # Once the explicit-year contract is present, legacy unscoped
            # frames must not fill a missing region with an unknown period.
            result["obyem_vvoda"] = {}
        if len(nonempty) == len(regions):
            common_years = set.intersection(*(set(tables) for tables in nonempty.values()))
            if common_years:
                common_year = max(common_years)
                current_years = {region: common_year for region in regions}
            else:
                for region in regions:
                    result["obyem_vvoda"].pop(region, None)
                self._report_issue(
                    "warning", "ERZ annual input has no common RF/Moscow year"
                )
        else:
            current_years = {
                region: max(tables) for region, tables in nonempty.items()
            }
        for region, year in current_years.items():
            current = annual[region][year]
            result["obyem_vvoda"][region] = current
            name_col = next((column for column in current.columns
                             if "Наименование" in str(column)), None)
            if name_col:
                for value in current[name_col].dropna().unique():
                    all_names.add(str(value).strip())
        result["obyem_vvoda_current_year"] = current_years

        result["all_developers"] = sorted(all_names)
        return self._apply_erz_nakopl_fallback(result)


    def load_erzrf_cards(self) -> pd.DataFrame:
        """Читает свежий cards_*.xlsx (sheet 'cards').

        Возвращает DataFrame с колонками включая 'name_card', 'slug',
        'regions_count' и Сдано/Перенос/Уточн по годам.

        Все «Сдано_YYYY_м²» и «Перенос_YYYY_м²» в xlsx — строки с пробелами
        как разделителями тысяч («2 185 178»). Конвертим их в _num колонки.
        """
        raw_files = lambda: self._raw_files(self.ERZRF_PATHS, ["cards_*.xlsx"], recursive=True)
        mart = self._load_realty_mart("erzrf_cards", raw_files)
        if mart is not None:
            return mart
        files = raw_files()
        if not files:
            return pd.DataFrame()
        latest = max(files, key=lambda p: p.stat().st_mtime)
        try:
            df = pd.read_excel(latest, sheet_name="cards")
        except Exception:  # noqa: BLE001
            return pd.DataFrame()

        def parse_num(v):
            if v is None or pd.isna(v) or v == "" or v == "-":
                return float("nan")
            if isinstance(v, (int, float)):
                return float(v)
            s = str(v).replace("\xa0", "").replace(" ", "").replace(",", ".")
            try:
                return float(s)
            except ValueError:
                return float("nan")

        for col in df.columns:
            cs = str(col)
            if (cs.startswith("Сдано_") and cs.endswith("_м²"))\
                    or (cs.startswith("Перенос_") and cs.endswith("_м²"))\
                    or cs.startswith("Строится"):
                df[f"{col}_num"] = df[col].apply(parse_num)
        if "history_status" in df.columns:
            missing_history = df["history_status"].eq("not_published")
            for col in [column for column in df.columns if str(column).endswith("_num")]:
                df.loc[missing_history, col] = float("nan")
        return df


    def load_escrow_manual(self) -> pd.DataFrame:
        """Читает «Наполняемость счетов.xlsx».

        Пообъектный реестр Москвы (ЕИСЖС): 537 объектов, по каждому —
        ГК застройщика, сумма кредита, задолженность, выручка, покрытие.
        Первая строка xlsx — длинный заголовок, реальная шапка во второй
        строке → header=1.
        """
        raw_files = lambda: self._raw_files(self.ESCROW_PATHS, ["*.xlsx"])
        mart = self._load_realty_mart("escrow_manual", raw_files)
        if mart is not None:
            return mart
        files = raw_files()
        if not files:
            return pd.DataFrame()
        latest = max(files, key=lambda p: p.stat().st_mtime)
        try:
            df = pd.read_excel(latest, sheet_name="Выгрузка", header=1)
        except Exception:  # noqa: BLE001
            return pd.DataFrame()
        return df


    def load_construction_operational(self) -> dict:
        """Current construction/sales snapshots plus permit-issue history."""
        empty = {
            "construction": pd.DataFrame(columns=[
                "region_key", "report_date", "report_period", "area_kind", "value_thousand_m2"
            ]),
            "sales": pd.DataFrame(),
            "permits": pd.DataFrame(columns=["year", "month", "kind", "value_thousand_m2"]),
            "permit_annual": pd.DataFrame(columns=["year", "kind", "value_thousand_m2"]),
            "source_file": "",
        }
        raw_files = lambda: self.source_files("construction_operational")
        # Migration-safe: before the first update an older manifest naturally
        # has no entry for this newly introduced mart, so read raw once.
        mart = (self._load_realty_mart("construction_operational", raw_files)
                if self._realty_mart_manifest_entry("construction_operational") else None)
        if mart is not None:
            return mart
        json_files = self._raw_files(
            self.CONSTRUCTION_OPERATIONAL_PATHS, ["construction_operational_*.json"]
        )
        out = dict(empty)
        if json_files:
            latest = max(json_files, key=lambda path: path.stat().st_mtime)
            try:
                payload = json.loads(latest.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                payload = {}
            construction_rows = []
            for row in payload.get("construction") or []:
                construction_rows.append({
                    "region_key": row.get("region_key"),
                    "report_date": row.get("report_date", ""),
                    "report_period": row.get("report_period", ""),
                    "area_kind": row.get("area_kind"),
                    "value_thousand_m2": _parse_rasprod_number(row.get("area_thousand_m2")),
                })
            out["construction"] = pd.DataFrame(construction_rows)
            sales_rows = []
            for row in payload.get("sales") or []:
                item = {
                    "region_key": row.get("region_key"),
                    "report_date": row.get("report_date", ""),
                    "report_period": row.get("report_period", ""),
                }
                item.update({key: _parse_rasprod_number(value)
                             for key, value in (row.get("metrics") or {}).items()})
                sales_rows.append(item)
            out["sales"] = pd.DataFrame(sales_rows)
            out["source_file"] = str(latest)

        monitoring = self.load_monitoring_2_0()
        oks = monitoring.get("oks", pd.DataFrame()) if isinstance(monitoring, dict) else pd.DataFrame()
        required = {"Назначение", "Срок выдачи РС", "Год выдачи", "Общая площадь", "Жилая площадь"}
        if not oks.empty and required.issubset(oks.columns):
            frame = oks.copy()
            frame["issue_date"] = pd.to_datetime(frame["Срок выдачи РС"], errors="coerce")
            fallback_year = pd.to_numeric(frame["Год выдачи"], errors="coerce")
            missing = frame["issue_date"].isna() & fallback_year.notna()
            frame.loc[missing, "issue_date"] = pd.to_datetime(
                fallback_year[missing].astype(int).astype(str) + "-01-01", errors="coerce"
            )
            frame["year"] = frame["issue_date"].dt.year
            frame["month"] = frame["issue_date"].dt.month
            purpose = frame["Назначение"].astype(str).str.strip().str.casefold()
            frame["kind"] = ""
            frame.loc[purpose.eq("жилье"), "kind"] = "housing"
            frame.loc[purpose.eq("нежилье"), "kind"] = "nonresidential"
            total = pd.to_numeric(frame["Общая площадь"], errors="coerce")
            living = pd.to_numeric(frame["Жилая площадь"], errors="coerce")
            frame["value_thousand_m2"] = 0.0
            frame.loc[frame["kind"].eq("housing"), "value_thousand_m2"] = living / 1000
            frame.loc[frame["kind"].eq("nonresidential"), "value_thousand_m2"] = total / 1000
            frame = frame[
                frame["kind"].ne("") & frame["year"].between(2022, datetime.now().year)
                & frame["value_thousand_m2"].notna()
            ]
            if not frame.empty:
                out["permits"] = frame.groupby(
                    ["year", "month", "kind"], as_index=False
                )["value_thousand_m2"].sum()

        # The current OKS registry does not contain a complete early history.
        # Monitoring 2.0 keeps the monthly 2011–2021 permit series on
        # `Вспомогат1` and authoritative annual controls on
        # `Данные с 2011 года`.
        monitoring_files = self._raw_files(self.MONITORING_PATHS, ["monitoring_2_0_*.xlsx"])
        historical_rows: list[dict] = []
        annual_rows: list[dict] = []
        if monitoring_files:
            latest_monitoring = max(monitoring_files, key=lambda path: path.stat().st_mtime)
            try:
                history = pd.read_excel(latest_monitoring, sheet_name="Вспомогат1", header=None)
                annual_history = pd.read_excel(
                    latest_monitoring, sheet_name="Данные с 2011 года", header=None
                )
            except Exception:  # noqa: BLE001
                history = pd.DataFrame()
                annual_history = pd.DataFrame()
            month_names = {
                "янв": 1, "фев": 2, "мар": 3, "апр": 4, "май": 5, "июн": 6,
                "июл": 7, "авг": 8, "сен": 9, "окт": 10, "ноя": 11, "дек": 12,
            }
            for year_col, month_col, value_col, kind in (
                (1, 1, 3, "housing"),
                (5, 5, 6, "nonresidential"),
            ):
                year: int | None = None
                for _, row in history.iterrows():
                    raw_label = row.iloc[year_col] if year_col < len(row) else None
                    numeric_year = pd.to_numeric(raw_label, errors="coerce")
                    if pd.notna(numeric_year) and 2011 <= int(numeric_year) <= 2021:
                        year = int(numeric_year)
                        continue
                    label = str(row.iloc[month_col] if month_col < len(row) else "").strip().casefold()
                    month = next((number for stem, number in month_names.items()
                                  if label.startswith(stem)), None)
                    value = pd.to_numeric(row.iloc[value_col], errors="coerce") if value_col < len(row) else None
                    if year is not None and month is not None and pd.notna(value):
                        historical_rows.append({
                            "year": year, "month": month, "kind": kind,
                            "value_thousand_m2": float(value) / 1000,
                        })
            for marker, kind in (
                ("выдача рс жилье по годам", "housing"),
                ("выдача рс нежилье по годам", "nonresidential"),
            ):
                marker_rows = annual_history.index[
                    annual_history.iloc[:, 1].astype(str).str.strip().str.casefold().eq(marker)
                ].tolist() if annual_history.shape[1] > 2 else []
                if not marker_rows:
                    continue
                for row_index in range(marker_rows[0] + 1, len(annual_history)):
                    year = pd.to_numeric(annual_history.iat[row_index, 1], errors="coerce")
                    value = pd.to_numeric(annual_history.iat[row_index, 2], errors="coerce")
                    if pd.isna(year):
                        break
                    if 2011 <= int(year) <= datetime.now().year and pd.notna(value):
                        annual_rows.append({
                            "year": int(year), "kind": kind,
                            "value_thousand_m2": float(value),
                        })
        if historical_rows:
            historical = pd.DataFrame(historical_rows)
            out["permits"] = pd.concat([historical, out["permits"]], ignore_index=True)
            out["permits"] = out["permits"].groupby(
                ["year", "month", "kind"], as_index=False
            )["value_thousand_m2"].sum()
        if annual_rows:
            out["permit_annual"] = pd.DataFrame(annual_rows).drop_duplicates(
                ["year", "kind"], keep="last"
            )
        static_base = self._vvod_dir()
        static_controls = _load_static_vvod_rs(
            static_base / "static_vvod_rs_2011_2025.xlsx"
            if static_base is not None else Path()
        )["permits"]
        if not static_controls.empty:
            out["permit_annual"] = pd.concat(
                [out["permit_annual"], static_controls], ignore_index=True
            ).drop_duplicates(["year", "kind"], keep="last")
        return out


    def load_rasprodannost(self) -> dict:
        """Загружает свежий rasprodannost_<date>.xlsx.

        Возвращает dict:
          'kpi': DataFrame со столбцами region_key/year/month/month_name/report_period/
                 название/значение/значение_num/единица/прогноз_2026..2031+ (числовые тоже)
          'fed_okruga' / 'regions' / 'developers' / 'by_dev_volume' / 'by_population' /
          'by_class': DataFrames с region_key/year/month/section/наименование/
                 Объем жил. строительства/Распроданность/Стройготовность/Отношение
                 + соответствующие _num колонки
          'regions_available': list[str] — ['rf', 'msk']
          'periods': list[(year, month)] отсортированных
          'latest_period': (year, month) последний доступный вообще
          'periods_by_region': dict[str, list[(year, month)]]
          'latest_period_by_region': dict[str, (year, month)]
        """
        def add_region_periods(payload: dict) -> dict:
            """Add region-specific periods to raw and older mart payloads."""
            kdf = payload.get("kpi")
            by_region: dict[str, list[tuple[int, int]]] = {}
            if isinstance(kdf, pd.DataFrame) and not kdf.empty:
                required = {"region_key", "year", "month"}
                if required.issubset(kdf.columns):
                    for region, rows in kdf.groupby("region_key"):
                        periods = sorted({
                            (int(row["year"]), int(row["month"]))
                            for _, row in rows.iterrows()
                            if pd.notna(row.get("year")) and pd.notna(row.get("month"))
                        })
                        if periods:
                            by_region[str(region)] = periods
            payload["periods_by_region"] = by_region
            payload["latest_period_by_region"] = {
                region: periods[-1] for region, periods in by_region.items()
            }
            return payload

        raw_files = lambda: self._raw_files(self.RASPROD_PATHS, ["rasprodannost_*.xlsx"])
        mart = self._load_realty_mart("rasprodannost", raw_files)
        if mart is not None:
            return add_region_periods(mart)
        files = raw_files()
        if not files:
            return {
                "kpi": pd.DataFrame(),
                **{s: pd.DataFrame() for s in RASPROD_TABLE_SHEETS},
                "regions_available": [],
                "periods": [],
                "latest_period": None,
                "periods_by_region": {},
                "latest_period_by_region": {},
            }
        # Откат к более старому файлу если самый свежий битый: rasprod-чекер
        # мог быть убит по watchdog'у посреди скачивания и оставить
        # огрызок xlsx — pandas роняет всё приложение с BadZipFile.
        import zipfile
        files_sorted = sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)
        latest = None
        sheet_names = None
        for candidate in files_sorted:
            try:
                if candidate.stat().st_size < 1024:
                    raise zipfile.BadZipFile(f"too small: {candidate.stat().st_size}b")
                sheet_names = _excel_sheet_names(candidate)
                latest = candidate
                break
            except (zipfile.BadZipFile, OSError, ValueError) as exc:
                self._report_issue("warning",
                    f"Пропускаю битый файл {candidate.name}: {exc}. "
                    f"Откатываюсь на предыдущий."
                )
        if sheet_names is None or latest is None:
            self._report_issue("error", "Все rasprodannost_*.xlsx битые — нечего показать.")
            return {
                "kpi": pd.DataFrame(),
                **{s: pd.DataFrame() for s in RASPROD_TABLE_SHEETS},
                "regions_available": [],
                "periods": [],
                "latest_period": None,
                "periods_by_region": {},
                "latest_period_by_region": {},
            }
        out: dict = {"regions_available": [], "periods": [], "latest_period": None}

        # KPI
        if "kpi" in sheet_names:
            df = pd.read_excel(latest, sheet_name="kpi")
            df["значение_num"] = df["значение"].apply(_parse_rasprod_number)
            for col in df.columns:
                if col.startswith("прогноз_"):
                    df[f"{col}_num"] = df[col].apply(_parse_rasprod_number)
            out["kpi"] = df
        else:
            out["kpi"] = pd.DataFrame()

        # 6 таблиц
        # Имена колонок в xlsx могут содержать NBSP (\xa0), один или два пробела
        # подряд — поэтому матчим по prefix-логике (Распроданность/Стройготовность/
        # Объем/Отношение распроданности), а не по точному имени.
        def is_metric_col(col: str) -> bool:
            s = str(col)
            return (
                "Распроданность" in s
                or "Стройготовность" in s
                or "Объем жил" in s
                or s.startswith("Отношение распроданности")
            )

        for sheet in RASPROD_TABLE_SHEETS:
            if sheet not in sheet_names:
                out[sheet] = pd.DataFrame()
                continue
            df = pd.read_excel(latest, sheet_name=sheet)
            for col in df.columns:
                if is_metric_col(col):
                    df[f"{col}_num"] = df[col].apply(_parse_rasprod_number)
            out[sheet] = df

        # Собираем мета из KPI листа (там все периоды есть)
        if not out["kpi"].empty:
            kdf = out["kpi"]
            regions = sorted(kdf["region_key"].dropna().unique().tolist())
            out["regions_available"] = regions
            periods = sorted(set(
                (int(r["year"]), int(r["month"]))
                for _, r in kdf.iterrows()
                if pd.notna(r.get("year")) and pd.notna(r.get("month"))
            ))
            out["periods"] = periods
            out["latest_period"] = periods[-1] if periods else None
        return add_region_periods(out)


    def _vvod_dir(self) -> Path | None:
        for base in self.VVOD_PATHS:
            if base.exists():
                return base
        return None


    def load_vvod_static(self) -> dict:
        """Статичные справочники ввода недвижимости (млн м²).

        Возвращает tidy-DataFrame'ы:
          'msk_total'      : year, жильё, нежильё            (vvod «ввод недвижимости»)
          'rf_total'       : year, жильё, нежильё, общая     (Stroi_111)
          'msk_residential': year, МКД, ИЖС                  (vvod «жилая»)
          'msk_nonres'     : year, нежильё, нежилые_в_жилье, общая (vvod «нежилая» №1)
          'msk_nonres_branches': year, офисы, соц, пром, гостиницы (vvod «нежилая» №3)
        """
        empty = {k: pd.DataFrame() for k in
                 ("msk_total", "rf_total", "msk_residential",
                  "msk_nonres", "msk_nonres_branches")}
        base = self._vvod_dir()
        if base is None:
            return empty
        mart = self._load_realty_mart("vvod_static", lambda: self._raw_files([base], ["*.xls*", "*.txt"]))
        if mart is not None:
            return mart
        vvod_path = base / "vvod.xlsx"
        stroi_path = base / "Stroi_111_2025.xls"
        out = dict(empty)

        if vvod_path.exists():
            sheet_names = _excel_sheet_names(vvod_path)
            # имена листов могут быть обрезаны Excel'ем до 31 символа — матчим по префиксу
            def _sheet(prefix: str) -> str | None:
                return next((s for s in sheet_names if s.startswith(prefix)), None)

            s_total = _sheet("ввод недвижимости")
            if s_total:
                df = pd.read_excel(vvod_path, sheet_name=s_total, header=None)
                rows = _year_rows(df, 0)
                out["msk_total"] = pd.DataFrame({
                    "year": [int(_to_float(df.iat[i, 0])) for i in rows],
                    "жильё": [_to_float(df.iat[i, 1]) for i in rows],
                    "нежильё": [_to_float(df.iat[i, 2]) for i in rows],
                })

            s_res = _sheet("жилая недвижимость")
            if s_res:
                df = pd.read_excel(vvod_path, sheet_name=s_res, header=None)
                rows = _year_rows(df, 0)
                out["msk_residential"] = pd.DataFrame({
                    "year": [int(_to_float(df.iat[i, 0])) for i in rows],
                    "МКД": [_to_float(df.iat[i, 1]) for i in rows],
                    "ИЖС": [_to_float(df.iat[i, 2]) for i in rows],
                })

            s_non = _sheet("нежилая недвижимость")
            if s_non:
                df = pd.read_excel(vvod_path, sheet_name=s_non, header=None)
                # лист содержит 2 блока: №1 (нежильё/нежилые-в-жилье/общая) и
                # №3 (офисы/соц/пром/гостиницы), разделённые строкой-маркером «№3».
                n3 = None
                for i in range(len(df)):
                    if str(df.iat[i, 0]).strip() == "№3":
                        n3 = i
                        break
                stop1 = n3 if n3 is not None else len(df)
                rows1 = _year_rows(df, 0, start=0, stop=stop1)
                out["msk_nonres"] = pd.DataFrame({
                    "year": [int(_to_float(df.iat[i, 0])) for i in rows1],
                    "нежильё": [_to_float(df.iat[i, 1]) for i in rows1],
                    "нежилые_в_жилье": [_to_float(df.iat[i, 2]) for i in rows1],
                    "общая": [_to_float(df.iat[i, 3]) for i in rows1],
                })
                if n3 is not None:
                    rows3 = _year_rows(df, 0, start=n3, stop=len(df))
                    out["msk_nonres_branches"] = pd.DataFrame({
                        "year": [int(_to_float(df.iat[i, 0])) for i in rows3],
                        "офисы": [_to_float(df.iat[i, 1]) for i in rows3],
                        "соц": [_to_float(df.iat[i, 2]) for i in rows3],
                        "пром": [_to_float(df.iat[i, 3]) for i in rows3],
                        "гостиницы": [_to_float(df.iat[i, 4]) for i in rows3],
                    })

        # Exact annual Moscow controls supplied by the dashboard owner replace
        # the rounded housing and standalone non-residential series.
        static_controls = _load_static_vvod_rs(base / "static_vvod_rs_2011_2025.xlsx")["input"]
        if not static_controls.empty:
            housing = static_controls[static_controls["kind"].eq("housing")][
                ["year", "value_million_m2"]
            ].rename(columns={"value_million_m2": "жильё"})
            nonres = static_controls[static_controls["kind"].eq("nonresidential")][
                ["year", "value_million_m2"]
            ].rename(columns={"value_million_m2": "нежильё"})
            if out["msk_total"].empty:
                out["msk_total"] = housing.copy()
            else:
                out["msk_total"] = (
                    out["msk_total"].drop(columns=["жильё"], errors="ignore")
                    .merge(housing, on="year", how="outer")
                )
            if out["msk_nonres"].empty:
                out["msk_nonres"] = nonres.assign(нежилые_в_жилье=0.0)
            else:
                out["msk_nonres"] = (
                    out["msk_nonres"].drop(columns=["нежильё", "общая"], errors="ignore")
                    .merge(nonres, on="year", how="outer")
                )
            inside = pd.to_numeric(
                out["msk_nonres"].get("нежилые_в_жилье", 0), errors="coerce"
            ).fillna(0)
            standalone = pd.to_numeric(out["msk_nonres"]["нежильё"], errors="coerce")
            out["msk_nonres"]["общая"] = standalone + inside

        if stroi_path.exists():
            df = pd.read_excel(stroi_path, sheet_name=0, header=None)
            # ищем строку-заголовок с годами (в т.ч. со сносками «20221)»)
            yrow = None
            for i in range(min(6, len(df))):
                yrs = sum(1 for j in range(1, df.shape[1])
                          if _extract_year(df.iat[i, j]) is not None)
                if yrs >= 10:
                    yrow = i
                    break
            if yrow is not None:
                year_cols = {}
                for j in range(1, df.shape[1]):
                    y = _extract_year(df.iat[yrow, j])
                    if y is not None:
                        year_cols[y] = j

                def _row_by_label(needle: str) -> int | None:
                    for i in range(len(df)):
                        if needle in str(df.iat[i, 0]).lower():
                            return i
                    return None

                r_total = _row_by_label("общая площадь зданий")
                # «жилого назначения» / «нежилого назначения» встречаются дважды
                # (количество зданий и площадь) — берём те, что НИЖЕ строки «Общая площадь»
                r_zh = r_nzh = None
                for i in range(len(df)):
                    lab = str(df.iat[i, 0]).lower()
                    if r_total is not None and i > r_total:
                        if r_zh is None and "жилого назначения" in lab and "нежилого" not in lab:
                            r_zh = i
                        elif r_nzh is None and "нежилого назначения" in lab:
                            r_nzh = i
                yrs = sorted(y for y in year_cols if 2011 <= y <= 2025)
                out["rf_total"] = pd.DataFrame({
                    "year": yrs,
                    "жильё": [_to_float(df.iat[r_zh, year_cols[y]]) if r_zh else float("nan") for y in yrs],
                    "нежильё": [_to_float(df.iat[r_nzh, year_cols[y]]) if r_nzh else float("nan") for y in yrs],
                    "общая": [_to_float(df.iat[r_total, year_cols[y]]) if r_total else float("nan") for y in yrs],
                })

        return out


    def load_emiss_34118(self) -> pd.DataFrame:
        """РФ-ввод жилья из ЕМИСС 34118: DataFrame[year, МКД, ИЖС] в млн м².

        Берёт статичную базу (emiss_34118_base.xls) + свежий живой экспорт из
        downloads/ (если есть); живые годы перекрывают базу.
        """
        def raw_sources() -> list[Path]:
            out: list[Path] = []
            base_for_raw = self._vvod_dir()
            if base_for_raw is not None:
                out.extend(self._raw_files([base_for_raw], ["emiss_34118_base.xls"]))
            downloads_for_raw = self.DOWNLOADS_DIR
            if downloads_for_raw.exists():
                out.extend(self._raw_files(
                    [downloads_for_raw],
                    ["*Введено в действие общей площади жилых домов*.xls*"],
                ))
            return out

        mart = self._load_realty_mart("emiss_34118", raw_sources())
        if mart is not None:
            return mart

        from pipeline.commissioning_categories import EMISS_CATEGORIES
        periods = self.load_emiss_34118_periods()
        if periods.empty:
            return pd.DataFrame(columns=["year", *EMISS_CATEGORIES])
        annual = periods.loc[periods.region.eq("РФ") & periods.month.eq(12)
                             & periods.period_type.isin(["year", "ytd"])].copy()
        return annual.sort_values(["year", "source_file"]).drop_duplicates("year", keep="last").reset_index(drop=True)



    def load_emiss_34118_periods(self) -> pd.DataFrame:
        """Категории РФ/Москвы 34118 по месяцам/кварталам/годам, млн м²."""
        frames: list[pd.DataFrame] = []
        base = self._vvod_dir()
        if base is not None:
            bp = base / "emiss_34118_base.xls"
            if bp.exists():
                frames.append(_parse_emiss_34118_periods_file(bp))
        downloads = self.DOWNLOADS_DIR
        if downloads.exists():
            for path in sorted(
                downloads.glob("*Введено в действие общей площади жилых домов*.xls*"),
                key=lambda p: p.stat().st_mtime,
            ):
                frames.append(_parse_emiss_34118_periods_file(path))
        frames = [f for f in frames if f is not None and not f.empty]
        if not frames:
            return pd.DataFrame(
                columns=["region", "year", "month", "quarter", "period_type", "МКД", "ИЖС", "source_file"]
            )
        from pipeline.commissioning_categories import EMISS_CATEGORIES
        keys = ["region", "year", "month", "quarter", "period_type"]
        measured = {}
        for frame in frames:
            for raw in frame.to_dict("records"):
                key = tuple(raw[name] for name in keys)
                row = measured.setdefault(key, {name: raw[name] for name in keys})
                row["source_file"] = raw["source_file"]
                for metric in EMISS_CATEGORIES:
                    if pd.notna(raw.get(metric)):
                        for suffix in ("", "_source_file", "_source_label", "_source_row", "_source_column", "_source_precision_million"):
                            row[metric + suffix] = raw.get(metric + suffix)
        out = pd.DataFrame(measured.values())
        for metric in EMISS_CATEGORIES:
            if metric not in out:
                out[metric] = float("nan")
        return out.sort_values(["region", "year", "month", "period_type"]).reset_index(drop=True)


    def load_monitoring_2011_2026_static(self) -> dict[str, pd.DataFrame]:
        """Moscow housing totals and budget rows from monitoring sheet `2011-2026`.

        Values in the workbook are stored in thousand m²; dashboard charts use mln m².
        """
        from pipeline.monitoring_housing_annual import COLUMNS, read_housing_areas
        from pipeline.commissioning_forecasts import filename_date

        empty = {
            "housing_areas": pd.DataFrame(columns=COLUMNS),
            "residential_budget_split": pd.DataFrame(columns=["year", "Бюджет", "Небюджет", "Итого"]),
            "nonres_budget_split": pd.DataFrame(columns=["year", "Бюджет", "Небюджет", "Итого"]),
        }
        files = self._raw_files(self.MONITORING_PATHS, ["monitoring_2_0_*.xlsx"])
        if not files:
            return empty
        latest = max(files, key=lambda p: p.stat().st_mtime)
        try:
            sheet_names = _excel_sheet_names(latest)
        except Exception:  # noqa: BLE001
            return empty

        sheet = next((s for s in sheet_names if str(s).strip() == "2011-2026"), None)
        if sheet is None:
            return empty

        try:
            df = pd.read_excel(latest, sheet_name=sheet, header=None)
        except Exception:  # noqa: BLE001
            return empty

        try:
            filename = latest.resolve().relative_to(self.context.root).as_posix()
        except ValueError:
            filename = latest.name
        try:
            housing = read_housing_areas(df, filename, filename_date(latest))
        except ValueError as exc:
            self._report_issue("warning", f"Monitoring annual housing totals unavailable: {exc}")
            housing = empty["housing_areas"]

        def norm(value: object) -> str:
            if value is None or pd.isna(value):
                return ""
            return " ".join(str(value).replace("\n", " ").casefold().split())

        def strict_year(value: object) -> int | None:
            if value is None or pd.isna(value):
                return None
            if isinstance(value, (int, float)) and not pd.isna(value):
                year = int(value)
                return year if 2011 <= year <= 2026 and float(year) == float(value) else None
            text = str(value).strip()
            return int(text) if text.isdigit() and 2011 <= int(text) <= 2026 else None

        year_row = None
        year_cols: dict[int, int] = {}
        for i in range(min(12, len(df))):
            found: dict[int, int] = {}
            for j in range(df.shape[1]):
                year = strict_year(df.iat[i, j])
                if year is not None and 2011 <= year <= 2026:
                    found[year] = j
            if len(found) >= 10:
                year_row = i
                year_cols = found
                break
        if year_row is None or not year_cols:
            return empty

        section = ""
        residential_row = None
        nonres_row = None
        for i in range(year_row + 1, len(df)):
            label = norm(df.iat[i, 1]) if df.shape[1] > 1 else ""
            metric = norm(df.iat[i, 2]) if df.shape[1] > 2 else ""
            if label:
                section = label
            if "нежилые объекты" in section and "общая пл" in metric:
                nonres_row = i
            elif "жилые объекты" in section and "жилая пл" in metric:
                residential_row = i
            if residential_row is not None and nonres_row is not None:
                break

        def build(row_index: int | None) -> pd.DataFrame:
            if row_index is None:
                return pd.DataFrame(columns=["year", "Бюджет", "Небюджет", "Итого"])
            rows = []
            for year, col in sorted(year_cols.items()):
                total = _to_float(df.iat[row_index, col]) / 1000.0
                budget = _to_float(df.iat[row_index, col + 1]) / 1000.0 if col + 1 < df.shape[1] else float("nan")
                nonbudget = _to_float(df.iat[row_index, col + 2]) / 1000.0 if col + 2 < df.shape[1] else float("nan")
                rows.append({
                    "year": year,
                    "Бюджет": budget,
                    "Небюджет": nonbudget,
                    "Итого": total,
                })
            return pd.DataFrame(rows)

        return {
            "housing_areas": housing,
            "residential_budget_split": build(residential_row),
            "nonres_budget_split": build(nonres_row),
        }

    def load_commissioning_forecasts(self) -> dict:
        from openpyxl import load_workbook
        from pipeline.commissioning_forecasts import empty_forecasts, filename_date, read_commissioning_forecasts

        files = self.source_files("commissioning_forecasts")
        if not files:
            return empty_forecasts()
        path = max(files, key=lambda item: item.stat().st_mtime)
        try:
            filename = path.resolve().relative_to(self.context.root).as_posix()
        except ValueError:
            filename = path.name
        try:
            with path.open("rb") as stream:
                book = load_workbook(stream, read_only=True, data_only=True)
                try:
                    return read_commissioning_forecasts(book, filename, filename_date(path))
                finally:
                    book.close()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self._report_issue("warning", f"Прогнозы ввода недоступны: {type(exc).__name__}")
            result = empty_forecasts(filename, filename_date(path))
            result["notes"].append("Не удалось прочитать сохранённый лист прогноза.")
            return result

    def load_monitoring_annual_ihs(self) -> pd.DataFrame:
        """Completed Moscow IHS years with cell provenance, in million m²."""
        from pipeline.commissioning_forecasts import filename_date
        from pipeline.monitoring_annual import COLUMNS, SHEET, read_annual_ihs

        files = self.source_files("monitoring_annual_ihs")
        if not files:
            return pd.DataFrame(columns=COLUMNS)
        latest = max(files, key=lambda path: path.stat().st_mtime)
        try:
            filename = latest.resolve().relative_to(self.context.root).as_posix()
        except ValueError:
            filename = latest.name
        try:
            frame = pd.read_excel(latest, sheet_name=SHEET, header=None)
            result = read_annual_ihs(frame, filename, filename_date(latest))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self._report_issue("warning", f"Annual Moscow IHS history unavailable: {type(exc).__name__}")
            return pd.DataFrame(columns=COLUMNS)
        if result.empty:
            self._report_issue("warning", "No confirmed annual Moscow IHS cells; historical values remain unknown")
        return result

    def load_monitoring_operational_history(self) -> dict[str, object]:
        """Monthly Moscow commissioning history from `Данные с 2011 года`.

        The workbook stores monthly values in thousand m². The returned tidy
        tables preserve those units so callers can aggregate an arbitrary YTD.
        """
        empty: dict[str, object] = {
            "housing_monthly": pd.DataFrame(columns=["year", "month", "value_thousand_m2"]),
            "source_file": "",
            "source_date": "",
        }
        files = self._raw_files(self.MONITORING_PATHS, ["monitoring_2_0_*.xlsx"])
        if not files:
            return empty
        latest = max(files, key=lambda p: p.stat().st_mtime)
        try:
            frame = pd.read_excel(latest, sheet_name="Данные с 2011 года", header=None)
        except Exception:  # noqa: BLE001
            return empty

        housing = _parse_monitoring_housing_history(frame)
        if housing.empty:
            self._report_issue("warning", "Monthly housing history lacks the named housing block/month header; values remain unknown")

        match = re.search(r"(20\d{6})", latest.name)
        source_date = ""
        if match:
            source_date = f"{match.group(1)[6:8]}.{match.group(1)[4:6]}.{match.group(1)[:4]}"
        return {
            "housing_monthly": housing,
            "source_file": str(latest),
            "source_date": source_date,
        }
