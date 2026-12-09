"""Annual commissioning API; historical rules remain in the extracted pure module."""
from backend.excel_precision import precise_workbook
from io import BytesIO
import json

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from openpyxl import Workbook

from backend.generation_service import GenerationService
from backend.profile_service import FilterUnavailable, SourceUnavailable
from pipeline.annual_calculations import ANNUAL_CALCULATION_REVISION, annual_charts, annual_fact_period, annual_forecast

LOADERS = ("load_vvod_static", "load_emiss_34118", "load_emiss_34118_periods", "load_monitoring_2_0", "load_monitoring_2011_2026_static", "load_monitoring_annual_ihs", "load_commissioning_forecasts")


def catalog(data):
    if all(frame.empty for frame in data["load_vvod_static"].values()) and data["load_emiss_34118"].empty:
        raise SourceUnavailable("Annual commissioning sources are missing")
    return {"regions": [{"id": "msk", "label": "Москва"}, {"id": "rf", "label": "РФ"}]}


def report(data, options, region="msk"):
    chosen = next((item for item in options["regions"] if item["id"] == region), None)
    if chosen is None:
        raise FilterUnavailable("Annual region is unavailable")
    charts = annual_charts(data, chosen["label"])
    if not charts:
        raise SourceUnavailable("Annual report has no source data")
    forecasts = data.get("load_commissioning_forecasts", {})
    for chart in charts:
        year = chart["rows"][-1]["year"]
        chart["factPeriod"] = annual_fact_period(data, year, chosen["label"])
        forecast = annual_forecast(chart["id"], forecasts, year) if region == "msk" else None
        if forecast:
            chart["forecast"] = forecast
    notes = ["Единицы всех графиков: млн м²; период 2011–2026, реновация с 2017 года.",
             "Неизвестные значения остаются null. Итог периода неизвестен, если отсутствует хотя бы один год выбранного ряда.",
             "34118: общий ввод, ИЖС, сельский ИЖС и явно названный МКД — разные категории; сельский ИЖС входит в ИЖС и не прибавляется к нему."]
    if region == "rf":
        notes.extend(["МКД берётся только из явной категории источника или подтверждённого подтипа РВ. Общий ввод минус ИЖС не называется МКД.",
                      "Серый сегмент — жильё без подтверждённого вида; общий ввод служит отдельным контролем и не добавляется в сумму сегментов."])
        notes.append("ИЖС РФ до 2015 года не показывается; московская история мониторинга не используется для РФ.")
        notes.append("2026 год по РФ — нет годового итога; месячные и нарастающие значения источника не подменяют полный год.")
    else:
        notes.extend(["Москва: по пользовательскому согласованию всё жильё кроме ИЖС, включая прежнее «Жильё без подтверждённого вида» и 2011–2014 годы, относится к МКД. МКД = общий ввод - ИЖС при известных неотрицательных значениях и общем вводе не меньше ИЖС; это расчёт, а не прямое измерение исходной ячейки. ИЖС и общий ввод не меняются; общий ввод остаётся контролем вне суммы сегментов.",
                      "Если TOTAL или ИЖС неизвестен, сохраняется только независимо измеренный МКД без переноса неподтверждённого остатка. При недопустимых значениях, TOTAL < ИЖС или исходном МКД > TOTAL при неизвестном ИЖС МКД остаётся null; пропуски не заменяются нулями. Исходные категории и их происхождение сохранены в rawCategoryValues и rawCategoryProvenance, расчёт отражён в categoryProvenance.",
                      "Годовой ИЖС Москвы с 2011 года берётся из колонки «Год» блока «Ввод ИЖС, тыс. кв. м» листа «Данные с 2011 года» мониторинга 2.0; только завершённые годы с заполненным годовым итогом. Пропуски не восстанавливаются суммой месяцев.",
                      "МОП Москвы: (общая площадь жилых объектов − жилая площадь) / 1000 с листа «2011–2026» мониторинга 2.0 минус нежилые помещения в жилье из отдельного сегмента этого же графика. Площади листа — тыс. м², графика — млн м². Нежилые помещения вычитаются один раз; константы МОП не используются. При отсутствии исходных значений или отрицательном остатке МОП неизвестен.",
                      "2026 год по Москве дополняется реестром РВ мониторинга 2.0; исторические значения реновации сохранены из утверждённой страницы.",
                      "Дополнительные отрасли показываются при покрытии мониторингом не менее 95% годового объёма; иначе площадь остаётся в «Прочем».",
                      "Состав отраслей фиксирован для всех лет: доля более 10% хотя бы в одном году и не менее шести крупнейших групп; торговые объекты показываются отдельно независимо от порога."])
    result = {"region": chosen, "charts": charts, "notes": notes}
    if region == "msk" and forecasts:
        result["forecastSource"] = {"file": forecasts.get("source_file"), "date": forecasts.get("source_date"),
                                    "unitBasis": forecasts["unitBasis"], "notes": forecasts["notes"]}
    return result


def create_service(context, check_interval=5):
    return GenerationService(context, LOADERS, tuple(name.removeprefix("load_") for name in LOADERS),
                             catalog, report, check_interval, calculation_revision=ANNUAL_CALCULATION_REVISION)


def export_workbook(payload):
    book = Workbook()
    tab = book.active
    tab.title = "Report"
    tab.append(["Field", "Value"])
    for key in ("version", "generatedAt", "region", "source", "notes"):
        value = payload[key]
        tab.append([key, json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value])
    if "forecastSource" in payload:
        tab.append(["forecastSource", json.dumps(payload["forecastSource"], ensure_ascii=False)])
    for chart in payload["charts"]:
        if chart.get("factPeriod"):
            tab.append([chart["id"] + "/factPeriod", json.dumps(chart["factPeriod"], ensure_ascii=False)])
        if chart.get("forecast"):
            tab.append([chart["id"] + "/forecastMetric", json.dumps({key: value for key, value in chart["forecast"].items() if key != "points"}, ensure_ascii=False)])
        if chart.get("categoryProvenance"):
            tab.append([chart["id"] + "/categoryProvenance", json.dumps(chart["categoryProvenance"], ensure_ascii=False)])
        if chart.get("rawCategoryValues"):
            tab.append([chart["id"] + "/rawCategoryValues", json.dumps(chart["rawCategoryValues"], ensure_ascii=False)])
        if chart.get("rawCategoryProvenance"):
            tab.append([chart["id"] + "/rawCategoryProvenance", json.dumps(chart["rawCategoryProvenance"], ensure_ascii=False)])
    for chart in payload["charts"]:
        tab = book.create_sheet(chart["id"])
        tab.append([column["label"] for column in chart["columns"]])
        for row in chart["rows"]:
            tab.append([row[column["id"]] for column in chart["columns"]])
        summary = book.create_sheet(f"{chart['id']}_totals")
        summary.append(["From", "To", "Indicator", "million m2"])
        for period in chart["summaries"]:
            for row in period["values"]:
                summary.append([period["from"], period["to"], row["label"], row["value"]])
        if chart.get("forecast"):
            forecast = book.create_sheet(f"{chart['id']}_forecast")
            forecast.append(["Год", "Ряд", "Показатель", chart["unit"]])
            for point in chart["forecast"]["points"]:
                forecast.append([point["year"], "Прогноз", chart["forecast"]["metric"], point["value"]])
    for tab in book:
        tab.freeze_panes = "A2"
        tab.auto_filter.ref = tab.dimensions
        for column in tab.columns:
            tab.column_dimensions[column[0].column_letter].width = 30
        for row in tab:
            for cell in row:
                if isinstance(cell.value, str) and cell.value.lstrip().startswith(("=", "+", "-", "@")):
                    cell.value = "'" + cell.value
    buffer = BytesIO()
    precise_workbook(book)
    book.save(buffer)
    return buffer.getvalue()


def create_router(context, call, service=None):
    router = APIRouter(prefix="/api/v1/commissioning/annual")
    service = service or create_service(context)

    @router.get("/catalog")
    def options():
        return call(service.catalog, scope="Annual commissioning")

    @router.get("")
    def view(region: str = Query(default="msk", pattern="^(msk|rf)$")):
        return call(lambda: service.report(region=region), scope="Annual commissioning")

    @router.get("/export")
    def export(region: str = Query(default="msk", pattern="^(msk|rf)$"), required_version: str = Query(min_length=1, max_length=128)):
        payload = view(region)
        if required_version != payload["version"]:
            raise HTTPException(409, "Source changed; refresh the displayed report before exporting")
        return Response(export_workbook(payload), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="annual-commissioning.xlsx"',
                                 "X-Data-Version": payload["version"]})

    return router
