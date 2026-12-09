"""Operational commissioning endpoints preserving Moscow RV/history scope."""
from backend.excel_precision import precise_workbook
from io import BytesIO
import json

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from openpyxl import Workbook

from backend.generation_service import GenerationService
from backend.profile_service import FilterUnavailable
from pipeline.operational_calculations import OPERATIONAL_CALCULATION_REVISION, catalog, report


def build_report(*args, **kwargs):
    try:
        return report(*args, **kwargs)
    except LookupError as exc:
        raise FilterUnavailable(str(exc)) from exc


def create_service(context, check_interval=5):
    return GenerationService(context, ("load_vvod_static", "load_monitoring_2_0", "load_monitoring_operational_history", "load_commissioning_forecasts"),
                             ("vvod_static", "monitoring_2_0", "monitoring_operational_history", "commissioning_forecasts"),
                             catalog, build_report, check_interval, calculation_revision=OPERATIONAL_CALCULATION_REVISION)


def export_workbook(payload):
    def safe(value):
        return "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value

    book = Workbook()
    meta = book.active
    meta.title = "Report"
    meta.append(["Field", "Value"])
    for key in ("version", "generatedAt", "region", "periodLabel", "selection", "source", "sourceDetails", "notes"):
        value = payload[key]
        meta.append([key, safe(json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value)])
    if payload.get("forecastSource"):
        meta.append(["forecastSource", json.dumps(payload["forecastSource"], ensure_ascii=False)])
    for table in payload["tables"]:
        tab = book.create_sheet(table["id"])
        tab.append([column["label"] for column in table["columns"]])
        for row in table["rows"]:
            tab.append([safe(row[column["id"]]) for column in table["columns"]])
    tab = book.create_sheet("Structure")
    tab.append(["Indicator", "million m2"])
    for row in payload["treeRows"]:
        tab.append([safe(row["label"]), row["value"]])
    if "structure" in payload:
        tab = book.create_sheet("Monthly structure")
        tab.append(["Indicator", "million m2", "Known sum, million m2", "Monthly change, million m2", "Change to previous year, %",
                    "Renovation, million m2", "Renovation known sum, million m2", "Renovation monthly change, million m2", "Renovation change to previous year, %"])
        for row in payload["structure"]["rows"]:
            tab.append([safe(row["label"]), row["value"], row["knownSum"], row["monthChange"], row["yearChangePct"],
                        row["renovation"], row["renovationKnownSum"], row["renovationMonthChange"], row["renovationYearChangePct"]])
        if payload["structure"].get("areaEstimates"):
            tab = book.create_sheet("Area estimates")
            fields = ["period", "year", "month", "address", "permit", "sourceFile", "sourceSheet", "sourceRow",
                      "sourceGeneralArea", "livingArea", "livingShare", "generalArea", "mopArea", "objectName", "reconstructionBasis",
                      "sourceLivingArea", "calculatedArea"]
            tab.append(["Period", "Year", "Month", "Address", "RV permit", "Source file", "Source sheet", "Source row",
                        "Original general area, m2", "Living area (measured or calculated), m2", "Living / general share",
                        "General area (measured or calculated), m2", "Calculated MOP area, m2", "Source object name (K)", "Estimation basis",
                        "Original living area, m2", "Calculated area field"])
            for row in payload["structure"]["areaEstimates"]:
                tab.append([safe(row[field]) for field in fields])
    tab = book.create_sheet("Forecasts")
    tab.append(["Indicator", "Year", "Forecast, million m2"])
    for table in payload["tables"]:
        for row in table.get("annualForecasts", []):
            tab.append([safe(table["title"]), row["year"], row["value"]])
    for tab in book:
        tab.freeze_panes = "A2"
        tab.auto_filter.ref = tab.dimensions
        for column in tab.columns:
            tab.column_dimensions[column[0].column_letter].width = 40
    buffer = BytesIO()
    precise_workbook(book)
    book.save(buffer)
    return buffer.getvalue()


def create_router(context, call, service=None):
    router = APIRouter(prefix="/api/v1/commissioning/operational")
    service = service or create_service(context)

    @router.get("/catalog")
    def options():
        return call(service.catalog, scope="Operational commissioning")

    @router.get("")
    def view(month: int | None = Query(default=None, ge=1, le=12), exclude_mkd: bool = False,
             year: int | None = None, quarter: int = Query(default=1, ge=1, le=4), cumulative: bool = False):
        return call(lambda: service.report(month=month, exclude_mkd=exclude_mkd, year=year,
                                          quarter=quarter, cumulative=cumulative), scope="Operational commissioning")

    @router.get("/export")
    def export(month: int | None = Query(default=None, ge=1, le=12), exclude_mkd: bool = False,
               year: int | None = None, quarter: int = Query(default=1, ge=1, le=4), cumulative: bool = False,
               required_version: str = Query(min_length=1, max_length=128)):
        payload = view(month, exclude_mkd, year, quarter, cumulative)
        if required_version is not None and required_version != payload["version"]:
            raise HTTPException(409, "Source changed; refresh the displayed report before exporting")
        return Response(export_workbook(payload), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="operational-commissioning.xlsx"',
                                 "X-Data-Version": payload["version"]})

    return router
