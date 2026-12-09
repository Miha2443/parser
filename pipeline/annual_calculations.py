"""Annual commissioning with approved controls and explicit source categories."""
import math

import pandas as pd
from pipeline.data_access import MONTH_NAMES_RU, monitoring_by_year, month_label, quarter_label
from pipeline.report_values import records
from pipeline.renovation import renovation_living_by_year
from pipeline.monitoring_housing_annual import number

ANNUAL_CALCULATION_REVISION = "annual-sheet-housing-mop-excludes-embedded-v3"

COLORS = {"green": "#2c9869", "amber": "#d6a23f", "blue": "#398dcc", "teal": "#329d9c"}

TITLES = {"b1": "Ввод недвижимости", "b2_1": "МКД и ИЖС",
          "b2_2": "Бюджетное и небюджетное жильё · Москва", "b2_3": "Реновация · Москва",
          "b3_1": "Нежильё и нежилые помещения в жилье · Москва",
          "b3_2": "Бюджетное и небюджетное нежильё · Москва", "b3_3": "Нежильё по отраслям · Москва"}

FORECAST_METRICS = {
    "b1": ("Общая площадь жилья и отдельно стоящего нежилья", ("housing_total", "nonres_standalone")),
    "b2_1": ("Жилая площадь", ("housing_living",)),
    "b2_2": ("Жилая площадь", ("housing_living",)),
    "b2_3": ("Жилая площадь реновации", ("renovation_living",)),
    "b3_1": ("Нежильё, включая помещения в жилье", ("nonres_total",)),
    "b3_2": ("Отдельно стоящее нежильё", ("nonres_standalone",)),
    "b3_3": ("Отдельно стоящее нежильё", ("nonres_standalone",)),
}


def annual_fact_period(data, year, region):
    month = None
    rv = data["load_monitoring_2_0"].get("rv", pd.DataFrame())
    if region == "Москва" and {"Год ввода по Мосстату", "Месяц ввода по Мосстату"} <= set(rv.columns):
        selected = rv.loc[pd.to_numeric(rv["Год ввода по Мосстату"], errors="coerce").eq(year)]
        names = {name: index for index, name in enumerate(MONTH_NAMES_RU, 1)}
        months = selected["Месяц ввода по Мосстату"].map(lambda value: names.get(str(value).strip().casefold(), value))
        months = pd.to_numeric(months, errors="coerce")
        valid = months.loc[months.between(1, 12) & months.eq(months.round())]
        if not valid.empty:
            month = int(valid.max())
    return {"year": year, "month": month}


def annual_forecast(chart_id, source, current_year):
    """Only matched totals; no inferred category splits or missing-year fills."""
    if chart_id not in FORECAST_METRICS:
        return None
    metric, fields = FORECAST_METRICS[chart_id]
    points = []
    for row in source.get("rows", []):
        if row["year"] < current_year:
            continue
        values = [row.get(field) for field in fields]
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not math.isfinite(value) or value < 0 for value in values):
            continue
        points.append({"year": row["year"], "value": sum(values) / 1000})
    return {"metric": metric, "sourceFields": list(fields), "points": sorted(points, key=lambda point: point["year"])} if points else None


def append_chart(charts, frame, series, *, year_from, year_to, key, totals=True, height=360):
    years = list(range(year_from, year_to + 1))
    if frame is None or frame.empty:
        shown = pd.DataFrame({"year": years})
    else:
        shown = frame.set_index("year").reindex(years).reset_index()
    for column, _, _ in series:
        if column not in shown.columns:
            shown[column] = float('nan')
    columns = ["year"] + [column for column, _, _ in series]
    control = "TOTAL" if "TOTAL" in shown else None
    if control:
        columns.append(control)
    charts.append({"id": key, "title": TITLES[key], "unit": "млн м²", "totals": totals,
                   "columns": [{"id": "year", "label": "Год"}] + [{"id": col, "label": label} for col, label, _ in series]
                              + ([{"id": control, "label": "Общий ввод (контроль)"}] if control else []),
                   "rows": records(shown[columns]),
                   "series": [{"id": col, "name": label, "color": color,
                               "points": [{"x": str(int(row["year"])), "y": row[col]} for row in records(shown[columns])]}
                              for col, label, color in series],
                   "summaries": [{"from": year_from, "to": end,
                                  "values": [{"id": col, "label": label, "value": _sum_range(frame, col, year_from, end)}
                                             for col, label, _ in series]}
                                 for end in (2025, 2026)]})
    if control:
        charts[-1]["controlTotal"] = control
    provenance = [col for col in frame.columns if "_source_" in col] if frame is not None else []
    if provenance:
        charts[-1]["categoryProvenance"] = records(frame[["year", *provenance]])

C_ZH = COLORS['green']
C_NZH = '#7B8794'
C_IZHS = COLORS['amber']
C_NEBUDG = '#6743A7'
C_BUDG = COLORS['blue']
C_NZH_IN = COLORS['teal']
C_MOP = COLORS['amber']
BRANCH_COLORS = ['#2459A6', '#18864B', '#A45A00', '#A63876', '#6743A7', '#087E8B', '#B14730', '#5A748A', '#697586']
BRANCH_LABELS = {'офисы': 'Офисы', 'соц': 'Социальные объекты', 'пром': 'Промышленные', 'гостиницы': 'Гостиницы', 'торговля': 'Торговые объекты', 'транспорт': 'Транспорт', 'склады': 'Склады', 'жкх': 'ЖКХ'}

def ru_num(value, digits=1):
    if value is None or pd.isna(value):
        return '—'
    try:
        s = f'{float(value):,.{digits}f}'
    except (TypeError, ValueError):
        return str(value)
    return s.replace(',', ' ').replace('.', ',')

def _emiss_delta_from_ytd(df: pd.DataFrame, months: list[int]) -> pd.DataFrame:
    src = df[df['month'].isin(months)].copy()
    if src.empty:
        return src
    rows = []
    for _, g in src.sort_values(['year', 'month']).groupby('year'):
        prev = {'МКД': 0.0, 'ИЖС': 0.0}
        for _, row in g.iterrows():
            new = row.copy()
            for col in ('МКД', 'ИЖС'):
                value = float(row.get(col, 0) or 0)
                new[col] = max(value - prev[col], 0.0)
                prev[col] = value
            rows.append(new)
    return pd.DataFrame(rows)

def _emiss_annual_for_region(df: pd.DataFrame, region: str) -> pd.DataFrame:
    if df is None or df.empty or 'region' not in df.columns:
        return pd.DataFrame(columns=['year', 'МКД', 'ИЖС'])
    sub = df[(df['region'] == region) & df['period_type'].isin(['year', 'ytd']) & (df['month'] == 12)].copy()
    if sub.empty:
        return pd.DataFrame(columns=['year', 'МКД', 'ИЖС'])
    return sub.sort_values(['year', 'source_file']).drop_duplicates('year', keep='last').sort_values('year').reset_index(drop=True)

def _sum_range(df: pd.DataFrame, col: str, y0: int, y1: int) -> float | None:
    if df is None or df.empty or col not in df.columns:
        return None
    m = (df['year'] >= y0) & (df['year'] <= y1)
    selected = df.loc[m].set_index('year').reindex(range(y0, y1 + 1))
    values = pd.to_numeric(selected[col], errors='coerce')
    return None if values.isna().any() else float(values.sum())


def _monitoring_housing_categories(rv, year):
    required = {'Год ввода по Мосстату', 'Отрасли', 'Группировка', 'Подтип объекта', 'category_жилое'}
    if rv is None or rv.empty or not required <= set(rv.columns):
        return None
    part = rv.loc[pd.to_numeric(rv['Год ввода по Мосстату'], errors='coerce').eq(year)
                  & rv['Отрасли'].eq('Жилые объекты') & rv['Группировка'].eq('Жилье')]
    if part.empty:
        return None
    values = pd.to_numeric(part['category_жилое'], errors='coerce')
    if 'Жилая площадь_measured' in part:
        values = values.where(part['Жилая площадь_measured'])
    measured_sum = lambda selected: float('nan') if selected.empty or selected.isna().any() else float(selected.sum()) / 1e6
    filename = part['source_file'].iloc[0] if 'source_file' in part else 'Мониторинг 2.0 · РВ'
    row = {'year': year, 'TOTAL': measured_sum(values), 'source_file': filename,
           'TOTAL_source_file': filename, 'TOTAL_source_label': 'Жилые объекты · Жилье · category_жилое',
           'TOTAL_source_precision_million': 1e-6}
    for metric in ('МКД', 'ИЖС'):
        selected = values.loc[part['Подтип объекта'].astype(str).str.strip().eq(metric)]
        row[metric] = measured_sum(selected)
        row[metric + '_source_file'] = filename
        row[metric + '_source_label'] = metric
        row[metric + '_source_precision_million'] = 1e-6
        if 'source_row' in part:
            row[metric + '_source_rows'] = part.loc[selected.index, 'source_row'].tolist()
    return row


def _housing_composition(frame, *, confirmed_ihs_years=()):
    frame = frame.copy()
    for column in ('TOTAL', 'МКД', 'ИЖС'):
        if column not in frame:
            frame[column] = float('nan')
    # Source composition stays unclassified; Moscow's agreement is applied later.
    known = frame[['МКД', 'ИЖС']].sum(axis=1, min_count=1)
    residual = frame['TOTAL'] - known
    both = frame[['МКД', 'ИЖС']].notna().all(axis=1)
    precision = pd.Series(0.0, index=frame.index)
    for column in ('TOTAL', 'МКД', 'ИЖС'):
        source_precision = frame.get(column + '_source_precision_million', pd.Series(0.0001, index=frame.index))
        precision += pd.to_numeric(source_precision, errors='coerce').fillna(0.0001) / 2
    threshold = precision.where(both, 0.0) + 1e-12
    frame['Остальное_жильё'] = residual.where(frame['TOTAL'].notna() & known.notna() & residual.gt(threshold))
    unknown = frame[['МКД', 'ИЖС']].isna().all(axis=1)
    frame.loc[unknown, 'Остальное_жильё'] = frame.loc[unknown, 'TOTAL']
    before_ihs = frame['year'].lt(2015) & ~frame['year'].isin(confirmed_ihs_years)
    # Early IHS needs a confirmed annual source. Other raw early values remain
    # available in provenance, without turning a hidden value into a segment.
    frame.loc[before_ihs & frame['МКД'].isna(), 'Остальное_жильё'] = frame.loc[before_ihs & frame['МКД'].isna(), 'TOTAL']
    frame.loc[before_ihs, 'ИЖС'] = float('nan')
    return frame


def _moscow_housing_composition(frame):
    """Apply the user-agreed Moscow classification, not source-cell taxonomy."""
    frame = frame.copy()
    values = {column: pd.to_numeric(frame[column], errors='coerce') for column in ('TOTAL', 'МКД', 'ИЖС')}
    valid = {column: value.notna() & value.ge(0) & value.map(math.isfinite)
             for column, value in values.items()}
    both = valid['TOTAL'] & valid['ИЖС']
    calculated = both & values['TOTAL'].ge(values['ИЖС'])
    invalid = (frame['TOTAL'].notna() & ~valid['TOTAL']) | (frame['ИЖС'].notna() & ~valid['ИЖС'])
    conflict = invalid | (both & values['TOTAL'].lt(values['ИЖС']))
    conflict |= ~calculated & valid['TOTAL'] & valid['МКД'] & values['МКД'].gt(values['TOTAL'])
    replaced = calculated | conflict | ~valid['МКД']
    # A calculated value must not inherit an original MKD cell/row attribution.
    for column in frame.columns:
        if column.startswith('МКД_source_'):
            frame.loc[replaced, column] = None
    frame.loc[replaced, 'МКД'] = float('nan')
    frame.loc[calculated, 'МКД'] = values['TOTAL'] - values['ИЖС']
    frame['МКД_source_kind'] = 'source_category'
    frame['МКД_source_formula'] = None
    frame['МКД_source_reason'] = 'Неполный баланс: сохранён только исходный МКД; неизвестный остаток не переносится.'
    frame.loc[replaced, 'МКД_source_kind'] = 'insufficient_measurements'
    frame.loc[replaced, 'МКД_source_reason'] = 'Недостаточно измерений TOTAL/ИЖС и нет подтверждённого МКД; ноль не подставляется.'
    frame.loc[conflict, 'МКД_source_kind'] = 'unresolved_conflict'
    frame.loc[conflict, 'МКД_source_reason'] = 'Недопустимое значение TOTAL/ИЖС, TOTAL < ИЖС или исходный МКД > TOTAL при неизвестном ИЖС; МКД остаётся неизвестным.'
    frame.loc[calculated, 'МКД_source_kind'] = 'user_agreed_calculation'
    frame.loc[calculated, 'МКД_source_formula'] = 'МКД = TOTAL - ИЖС'
    frame.loc[calculated, 'МКД_source_label'] = 'Пользовательское согласование: МКД = общий ввод - ИЖС'
    frame.loc[calculated, 'МКД_source_reason'] = 'Не прямое измерение исходной ячейки; всё жильё кроме ИЖС отнесено к МКД.'
    precision = [pd.to_numeric(frame.get(column + '_source_precision_million', pd.Series(float('nan'), index=frame.index)),
                               errors='coerce') for column in ('TOTAL', 'ИЖС')]
    frame.loc[calculated, 'МКД_source_precision_million'] = precision[0] + precision[1]
    # Without both controls the old grey remainder is not confirmed non-IHS.
    frame['Остальное_жильё'] = float('nan')
    return frame


def _upsert_year(df: pd.DataFrame, row: dict) -> pd.DataFrame:
    row_df = pd.DataFrame([row])
    if df is None or df.empty:
        return row_df
    return pd.concat([df, row_df], ignore_index=True).drop_duplicates(subset=['year'], keep='last')

def _budget_split_with_2026(static_df: pd.DataFrame, live_2026: pd.DataFrame) -> pd.DataFrame:
    cols = ['year', 'Небюджет', 'Бюджет']
    base = pd.DataFrame(columns=cols)
    if static_df is not None and (not static_df.empty):
        base = static_df[static_df['year'].between(2011, 2025)].copy()
        base = base[[c for c in cols if c in base.columns]]
    if live_2026 is not None and (not live_2026.empty):
        base = pd.concat([base, live_2026[cols]], ignore_index=True)
    return base.drop_duplicates(subset=['year'], keep='last').sort_values('year')

def _sheet_mop_rows(data, headline):
    """Use measured sheet totals minus the very same embedded-space trace.

    Gross housing totals already include embedded nonresidential space. Never
    call the whole gross-minus-living residual MOP or count that space twice.
    """
    source = data.get('load_monitoring_2011_2026_static', {}).get('housing_areas', pd.DataFrame())
    if source.empty:
        return pd.DataFrame(columns=['year', 'МОП'])
    embedded = headline.set_index('year')['нежилые_в_жилье']
    rows = []
    for raw in source.to_dict('records'):
        year = int(raw['year'])
        gross = number(raw.get('housing_source_gross_value'))
        living = number(raw.get('housing_source_living_value'))
        inside = number(embedded.get(year))
        value = (gross - living) / 1000 - inside if all(v is not None for v in (gross, living, inside)) else None
        if value is not None and value < 0:
            value = None  # Invalid inputs remain unknown, never clamped to zero.
        rows.append({
            'year': year, 'МОП': float(value) if value is not None else None,
            **{key.replace('housing_source_', 'МОП_source_'): val for key, val in raw.items() if key.startswith('housing_source_')},
            'МОП_source_formula': '(общая площадь - жилая площадь) / 1000 - нежилые помещения в жилье',
            'МОП_source_embedded_value_million': float(inside) if inside is not None else None,
            'МОП_source_embedded_basis': 'Реестр РВ' if year == 2026 else 'Годовой ряд нежилых помещений в жилье',
        })
    return pd.DataFrame(rows)

def _monitoring_nonres_row(rv: pd.DataFrame, year: int) -> dict | None:
    required = {'Год ввода по Мосстату', 'category_нежилое_отдельное', 'category_нежилое_в_жилом'}
    if rv is None or rv.empty or (not required.issubset(set(rv.columns))):
        return None
    part = rv[pd.to_numeric(rv['Год ввода по Мосстату'], errors='coerce') == year]
    if part.empty:
        return None
    standalone = float(pd.to_numeric(part['category_нежилое_отдельное'], errors='coerce').fillna(0).sum()) / 1000000.0
    in_housing = float(pd.to_numeric(part['category_нежилое_в_жилом'], errors='coerce').fillna(0).sum()) / 1000000.0
    if standalone == 0 and in_housing == 0:
        return None
    return {'year': year, 'нежильё': standalone, 'нежилые_в_жилье': in_housing, 'общая': standalone + in_housing}

def _monitoring_nonres_branch_row(rv: pd.DataFrame, year: int) -> dict | None:
    nonres = _monitoring_nonres_row(rv, year)
    if not nonres or rv is None or rv.empty or ('Отрасли' not in rv.columns):
        return None
    part = rv[pd.to_numeric(rv['Год ввода по Мосстату'], errors='coerce') == year].copy()
    if 'category_нежилое_отдельное' not in part.columns:
        return None
    area = pd.to_numeric(part['category_нежилое_отдельное'], errors='coerce').fillna(0)
    industries = part['Отрасли'].fillna('').astype(str).str.casefold()

    def matches(*tokens: str):
        mask = pd.Series(False, index=part.index)
        for token in tokens:
            mask |= industries.str.contains(token, regex=False)
        return mask
    masks = {'офисы': matches('административно-деловые'), 'соц': matches('доу', 'школ', 'образователь', 'лечебно', 'спортивно', 'культов', 'культурно', 'социально'), 'пром': matches('производ', 'пром'), 'гостиницы': matches('гостини'), 'торговля': matches('торгов'), 'транспорт': matches('транспорт'), 'склады': matches('склад'), 'жкх': matches('жкх', 'коммуналь')}
    assigned = pd.Series(False, index=part.index)
    result = {'year': year}
    for category, mask in masks.items():
        selected = mask & ~assigned
        result[category] = float(area[selected].sum()) / 1000000.0
        assigned |= selected
    return result

def annual_headline_frame(data, region="Москва"):
    """One authoritative definition for annual and weekly reconciliation."""
    vvod = data['load_vvod_static']
    mon = data['load_monitoring_2_0']
    rv = mon.get('rv', pd.DataFrame())
    is_msk = region == 'Москва'
    if is_msk:
        b1 = vvod['msk_total'][['year', 'жильё']].copy()
        nonres_split = vvod['msk_nonres'][['year', 'нежильё', 'нежилые_в_жилье']].copy()
        b1 = b1.merge(nonres_split, on='year', how='outer')
        zh26 = monitoring_by_year(rv, gruppirovka='Жилье', value_col='Жилая площадь', year_from=2026, year_to=2026)
        v_zh = float(zh26['value'].iloc[0]) if not zh26.empty else float('nan')
        nonres26 = _monitoring_nonres_row(rv, 2026)
        if not pd.isna(v_zh) or nonres26:
            row26 = {'year': 2026, 'жильё': v_zh}
            if nonres26:
                row26.update({'нежильё': nonres26['нежильё'], 'нежилые_в_жилье': nonres26['нежилые_в_жилье']})
            b1 = _upsert_year(b1, row26)
        b1 = b1.merge(_sheet_mop_rows(data, b1), on='year', how='outer')
    else:
        b1 = vvod['rf_total'][['year', 'жильё', 'нежильё']].copy()
    return b1


def annual_charts(data, region):
    charts = []
    vvod = data['load_vvod_static']
    emiss = data['load_emiss_34118']
    emiss_periods = data['load_emiss_34118_periods']
    mon = data['load_monitoring_2_0']
    monitoring_static = data['load_monitoring_2011_2026_static']
    rv = mon.get('rv', pd.DataFrame())
    if all((v.empty for v in vvod.values())) and emiss.empty:
        return charts
    is_msk = region == 'Москва'
    YF, YT = (2011, 2026)
    b1 = annual_headline_frame(data, region)
    b1_series = [('жильё', 'Жильё', C_ZH), ('нежильё', 'Нежильё', C_NZH)]
    if is_msk:
        b1_series = [('жильё', 'Жильё', C_ZH), ('МОП', 'МОП', C_MOP), ('нежилые_в_жилье', 'Нежилье в жилье', C_NZH_IN), ('нежильё', 'Нежилье', C_NZH)]
    append_chart(charts, b1, b1_series, year_from=YF, year_to=YT, key='b1', height=320)
    for y0, y1 in [(2011, 2025), (2011, 2026)]:
        zh = _sum_range(b1, 'жильё', y0, y1)
        mop_sum = _sum_range(b1, 'МОП', y0, y1) if is_msk else 0.0
        nzh = _sum_range(b1, 'нежильё', y0, y1)
        nzh_in = _sum_range(b1, 'нежилые_в_жилье', y0, y1) if is_msk else 0.0
        has26 = not is_msk and y1 == 2026
        mop_line = f'- {ru_num(mop_sum)} млн м² МОП\n' if is_msk else ''
        nzh_in_line = f'- {ru_num(nzh_in)} млн м² нежилья в жилье\n' if is_msk else ''
    emiss_region = 'Москва' if is_msk else 'РФ'
    b2_1 = _emiss_annual_for_region(emiss_periods, emiss_region)
    if b2_1.empty:
        b2_1 = vvod['msk_residential'].copy() if is_msk else emiss.copy()
    # Approved totals remain controls when no source supplies a category split.
    controls = vvod['msk_total' if is_msk else 'rf_total'][['year', 'жильё']].rename(columns={'жильё': 'approved_total'})
    b2_1 = b2_1.merge(controls, on='year', how='outer')
    if 'TOTAL' not in b2_1:
        b2_1['TOTAL'] = float('nan')
    absent = b2_1['TOTAL'].isna() & b2_1['approved_total'].notna()
    b2_1.loc[absent, 'TOTAL'] = b2_1.loc[absent, 'approved_total']
    b2_1.loc[absent, 'TOTAL_source_file'] = 'static_vvod_rs_2011_2025.xlsx' if is_msk else 'vvod.xlsx'
    b2_1.loc[absent, 'TOTAL_source_label'] = 'Утверждённый годовой контроль жилья'
    b2_1.loc[absent, 'TOTAL_source_precision_million'] = 0.001
    confirmed_ihs_years = ()
    if is_msk:
        history = data.get('load_monitoring_annual_ihs', pd.DataFrame())
        if not history.empty:
            history = history.loc[history['region'].eq('Москва') & history['period_type'].eq('year')
                                  & history['month'].eq(12) & history['year'].between(YF, YT - 1)
                                  & history['ИЖС'].notna()]
            confirmed_ihs_years = tuple(history['year'])
            # Select IHS independently, before the Moscow presentation rule.
            columns = sorted({column for source in (b2_1, history) for column in source
                              if column == 'ИЖС' or column.startswith('ИЖС_source_')})
            b2_1 = b2_1.merge(history.reindex(columns=['year', *columns]), on='year', how='outer',
                              suffixes=('_previous', ''), validate='one_to_one')
            for column in columns:
                previous = column + '_previous'
                if previous in b2_1:
                    b2_1[column] = b2_1[column].where(b2_1['year'].isin(confirmed_ihs_years), b2_1[previous])
                    b2_1 = b2_1.drop(columns=previous)
        row26 = _monitoring_housing_categories(rv, 2026)
        if row26:
            b2_1 = _upsert_year(b2_1, row26)
    raw_columns = ('year', 'TOTAL', 'МКД', 'ИЖС', 'ИЖС_сельское', 'Жилые_здания') if is_msk else ('year', 'TOTAL', 'МКД', 'ИЖС')
    raw_categories = records(b2_1[[column for column in raw_columns if column in b2_1]])
    if is_msk:
        raw_provenance = records(b2_1[['year', *[column for column in b2_1 if '_source_' in column]]])
    b2_1 = _housing_composition(b2_1, confirmed_ihs_years=confirmed_ihs_years)
    if is_msk:
        b2_1 = _moscow_housing_composition(b2_1)
    series = [('МКД', 'МКД', C_ZH), ('ИЖС', 'ИЖС', C_IZHS)]
    if b2_1['Остальное_жильё'].notna().any():
        series.append(('Остальное_жильё', 'Жильё без подтверждённого вида', '#7B8794'))
    append_chart(charts, b2_1, series, year_from=YF, year_to=YT, key='b2_1', height=300)
    charts[-1]['rawCategoryValues'] = raw_categories
    if is_msk:
        charts[-1]['rawCategoryProvenance'] = raw_provenance
    if is_msk:
        nb = monitoring_by_year(rv, gruppirovka='Жилье', istochnik=['Внебюджет'], value_col='Жилая площадь', year_from=2026, year_to=2026).rename(columns={'value': 'Небюджет'})
        bd = monitoring_by_year(rv, gruppirovka='Жилье', istochnik=['Городской бюджет', 'Федеральный бюджет'], value_col='Жилая площадь', year_from=2026, year_to=2026).rename(columns={'value': 'Бюджет'})
        live_b2_2 = pd.merge(nb, bd, on='year', how='outer')
        b2_2 = _budget_split_with_2026(monitoring_static['residential_budget_split'], live_b2_2)
        append_chart(charts, b2_2, [('Небюджет', 'Небюджет', C_NEBUDG), ('Бюджет', 'Бюджет', C_BUDG)], year_from=YF, year_to=YT, key='b2_2', height=300)
        b2_3 = renovation_living_by_year(rv, YT)
        append_chart(charts, b2_3, [('Реновация', 'Реновация', C_ZH)], year_from=2017, year_to=YT, key='b2_3', height=280, totals=False)
    if not is_msk:
        return charts
    b3_1 = vvod['msk_nonres'].copy()
    nonres26 = _monitoring_nonres_row(rv, 2026)
    if nonres26:
        b3_1 = _upsert_year(b3_1, nonres26)
    append_chart(charts, b3_1, [('нежильё', 'Нежильё', C_NZH), ('нежилые_в_жилье', 'Нежилые в жилье', C_NZH_IN)], year_from=YF, year_to=YT, key='b3_1', height=300)
    nb3 = monitoring_by_year(rv, istochnik=['Внебюджет'], value_col='category_нежилое_отдельное', year_from=2026, year_to=2026).rename(columns={'value': 'Небюджет'})
    bd3 = monitoring_by_year(rv, istochnik=['Городской бюджет', 'Федеральный бюджет'], value_col='category_нежилое_отдельное', year_from=2026, year_to=2026).rename(columns={'value': 'Бюджет'})
    live_b3_2 = pd.merge(nb3, bd3, on='year', how='outer')
    b3_2 = _budget_split_with_2026(monitoring_static['nonres_budget_split'], live_b3_2)
    append_chart(charts, b3_2, [('Небюджет', 'Небюджет', C_NEBUDG), ('Бюджет', 'Бюджет', C_BUDG)], year_from=YF, year_to=YT, key='b3_2', height=300)
    br = vvod['msk_nonres_branches'].copy()
    for year in range(2017, 2027):
        live_branch = _monitoring_nonres_branch_row(rv, year)
        if not live_branch:
            continue
        static_total = b3_1.loc[b3_1['year'].eq(year), 'нежильё']
        live_total = _monitoring_nonres_row(rv, year)
        if year < 2026 and (static_total.empty or not live_total or live_total['нежильё'] < float(static_total.iloc[0]) * 0.95):
            continue
        br = _upsert_year(br, live_branch)
    if not br.empty:
        tot = b3_1[['year', 'нежильё']] if not b3_1.empty else pd.DataFrame()
        br = br.merge(tot, on='year', how='left')
        branch_cols = list(BRANCH_LABELS)
        for col in branch_cols:
            if col not in br.columns:
                br[col] = 0.0
        br[branch_cols] = br[branch_cols].fillna(0)
        detailed = br[br['year'].ge(2022)]
        totals_by_branch = detailed[branch_cols].sum().sort_values(ascending=False)
        yearly_shares = detailed[branch_cols].div(detailed['нежильё'].replace(0, float('nan')), axis=0)
        over_ten_percent = yearly_shares.gt(0.1).any(axis=0)
        leading = set(totals_by_branch.head(6).index)
        # Trade is an independent source category, even below the display cutoff.
        selected = [col for col in branch_cols if col == 'торговля' or col in leading or over_ten_percent[col]]
        selected_sum = br[selected].sum(axis=1)
        scale = (br['нежильё'].fillna(0) / selected_sum.replace(0, float('nan'))).clip(upper=1).fillna(1)
        br[selected] = br[selected].mul(scale, axis=0)
        br['прочее'] = (br['нежильё'].fillna(0) - br[selected].sum(axis=1)).clip(lower=0)
        series3 = [(col, BRANCH_LABELS[col], BRANCH_COLORS[branch_cols.index(col)]) for col in selected]
        series3.append(('прочее', 'Прочее / без детализации', BRANCH_COLORS[-1]))
        append_chart(charts, br, series3, year_from=YF, year_to=YT, key='b3_3', height=300)
        for y0, y1 in [(2011, 2025), (2011, 2026)]:
            lines = '\n'.join((f'- {BRANCH_LABELS[col]}: {ru_num(_sum_range(br, col, y0, y1))} млн м²' for col in selected))
    return charts
