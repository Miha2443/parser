"""Weekly summaries and permission-separated, version-pinned registry exports."""
from backend.excel_precision import precise_workbook
from io import BytesIO
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from openpyxl import Workbook

from backend.generation_service import GenerationService
from backend.profile_service import FilterUnavailable, SourceUnavailable
from pipeline import weekly_commissioning as calculations


def catalog(data):
    try:
        return calculations.catalog(data)
    except ValueError as exc:
        raise SourceUnavailable(str(exc)) from None


def report(data, options, **filters):
    try:
        return calculations.report(data, options, **filters)
    except LookupError as exc:
        raise FilterUnavailable(str(exc)) from None
    except ValueError as exc:
        raise SourceUnavailable(str(exc)) from None


def create_service(context, check_interval=5):
    return GenerationService(context, ("load_monitoring_2_0", "load_vvod_static", "load_monitoring_2011_2026_static"),
                             ("monitoring_2_0", "vvod_static", "monitoring_2011_2026_static"), catalog, report,
                             check_interval, calculation_revision=calculations.REVISION)


def export_workbook(summary, objects):
    book = Workbook()
    sheet = book.active
    sheet.title = "Сводка"
    sheet.append(["Показатель", "Значение"])
    for label, value in (("Год", summary["year"]), ("Неделя", summary["week"]), ("Режим", "Накопленный ввод" if summary["mode"] == "cumulative" else "За неделю"),
                         ("Площадь", summary["metricLabel"]), ("Единица", "м²"), ("Дата среза", summary["cutoff"]), ("Версия", summary["version"])):
        sheet.append([label, value])
    for key, label in (("valueM2", "Ввод в выбранном периоде, м²"), ("weekM2", "Прирост за неделю, м²"),
                       ("previousM2", "Накопленно до выбранной недели, м²"), ("records", "Записей в выбранном периоде")):
        sheet.append([label, summary["summary"][key]])
    for key, label in (("annualM2", "Годовой контроль, м²"), ("registryM2", "Годовой реестр, м²"),
                       ("datedM2", "Распределено по неделям, м²"), ("undatedM2", "Без даты недели, м²"),
                       ("undatedRecords", "Записей без даты недели"), ("undatedAreaRecords", "Из них с ненулевой площадью"), ("differenceM2", "Разница годового контроля и реестра, м²"),
                       ("missingValues", "Записей с неподтверждённой площадью")):
        sheet.append([label, summary["reconciliation"][key]])
    sheet.append(["Сверка", "Суммы сходятся" if summary["reconciliation"]["balanced"] else "Требуется сверка источников"])
    comparison = summary["weekComparison"]
    sheet.append(["Сравнение с такой же неделей прошлого года", "Есть сопоставимый период" if comparison["status"] == "available" else "Нет сопоставимых данных"])
    for key, label in (("year", "Год сравнения"), ("previousStart", "Начало периода прошлого года"),
                       ("previousEnd", "Конец периода прошлого года"), ("previousM2", "Ввод за сравниваемую неделю прошлого года, м²"),
                       ("changeM2", "Разница с такой же неделей прошлого года, м²"), ("changePct", "Изменение к такой же неделе прошлого года, %")):
        sheet.append([label, comparison[key]])
    for note in summary.get("notes", []):
        sheet.append(["Правила расчёта", note])
    weeks = book.create_sheet("Недели")
    weeks.append(["Неделя", "Начало", "Конец", "За неделю, м²", "Накопленно, м²", "Записей за неделю"])
    for row in summary["weeks"]:
        weeks.append([row[k] for k in ("id", "start", "end", "weekM2", "cumulativeM2", "weekRecords")])
    details = book.create_sheet("Объекты")
    fields = ("date", "permit", "uin", "name", "address", "okrug", "district", "developer", "industry", "valueM2", "housingM2", "mopM2", "embeddedM2", "standaloneM2")
    details.append(["Дата ввода по Мосстату", "Номер РВ", "УИН", "Объект", "Адрес", "Округ", "Район", "Группа компаний", "Отрасль", "Выбранная площадь, м²", "Жилая площадь, м²", "МОП, м²", "Нежилое в жилье, м²", "Отдельное нежильё, м²"])
    for row in objects["objects"]:
        details.append([row[key] for key in fields])
    for tab in book:
        tab.freeze_panes = "A2"
        tab.auto_filter.ref = tab.dimensions
        for column in tab.columns:
            tab.column_dimensions[column[0].column_letter].width = 28
        for row in tab:
            for cell in row:
                if isinstance(cell.value, str) and cell.value.lstrip().startswith(("=", "+", "-", "@")):
                    cell.value = "'" + cell.value
    buffer = BytesIO()
    precise_workbook(book)
    book.save(buffer)
    book.close()
    return buffer.getvalue()


def create_router(context, call, service=None):
    router = APIRouter(prefix="/api/v1/commissioning/weekly")
    service = service or create_service(context)

    def payload(year, week, mode, metric, **kwargs):
        return call(lambda: service.report(year=year, week=week, mode=mode, metric=metric, **kwargs), scope="Weekly commissioning")

    @router.get("/catalog")
    def options():
        return call(service.catalog, scope="Weekly commissioning")

    @router.get("")
    def view(year: int | None = Query(default=None, ge=2023, le=2100), week: str | None = Query(default=None, max_length=16),
             mode: Literal["cumulative", "week"] = "cumulative", metric: Literal["total", "housing", "nonresidential", "mop"] = "total"):
        return payload(year, week, mode, metric)

    @router.get("/objects")
    def objects(required_version: str = Query(min_length=1, max_length=128), year: int | None = Query(default=None, ge=2023, le=2100),
                week: str | None = Query(default=None, max_length=16), mode: Literal["cumulative", "week"] = "cumulative",
                metric: Literal["total", "housing", "nonresidential", "mop"] = "total", offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=200)):
        result = payload(year, week, mode, metric, view="objects", offset=offset, limit=limit)
        if result["version"] != required_version:
            raise HTTPException(409, "Данные обновились. Обновите страницу.")
        return result

    @router.get("/export")
    def export(required_version: str = Query(min_length=1, max_length=128), year: int | None = Query(default=None, ge=2023, le=2100),
               week: str | None = Query(default=None, max_length=16), mode: Literal["cumulative", "week"] = "cumulative",
               metric: Literal["total", "housing", "nonresidential", "mop"] = "total"):
        summary = payload(year, week, mode, metric)
        detail = payload(summary["year"], summary["week"], mode, metric, view="objects", limit=None)
        if summary["version"] != required_version or detail["version"] != required_version:
            raise HTTPException(409, "Данные обновились. Обновите страницу.")
        return Response(export_workbook(summary, detail), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="weekly-{summary["year"]}-{summary["week"]}.xlsx"', "X-Data-Version": required_version})

    return router
