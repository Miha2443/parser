"""Existing Moscow real estate stock, independent of construction collectors."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from backend.moscow_property_service import MoscowPropertyService


def create_router(context, call):
    router = APIRouter()
    service = MoscowPropertyService(context)
    from backend.moscow_property_export_jobs import PropertyExportJobs
    jobs = PropertyExportJobs()

    @router.get("/api/v1/moscow-property")
    def report(district: list[str] | None = Query(default=None, max_length=133),
               okrug: list[str] | None = Query(default=None, max_length=12),
               source_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")):
        return call(service.report, district, okrug, source_date, scope="Moscow property")

    @router.post("/api/v1/moscow-property/export", status_code=202)
    def export(required_version: str = Query(min_length=1, max_length=128),
               kind: Literal["map", "categories"] = "map",
               district: list[str] | None = Query(default=None, max_length=133),
               okrug: list[str] | None = Query(default=None, max_length=12),
               source_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")):
        payload = call(service.report, district, okrug, source_date, scope="Moscow property export")
        if payload["version"] != required_version:
            raise HTTPException(409, "Данные изменились. Обновите страницу перед скачиванием.")
        return jobs.start(service, payload, kind)

    @router.get("/api/v1/moscow-property/export/{job_id}")
    def export_status(job_id: str):
        return jobs.status(job_id)

    @router.get("/api/v1/moscow-property/export/{job_id}/file")
    def export_file(job_id: str):
        from backend.moscow_property_export import MIME
        job = jobs.download(job_id)
        return FileResponse(job['path'], media_type=MIME,
                            filename=f"moscow-stock-{job['kind']}-{job['sourceDate']}.xlsx",
                            headers={"X-Data-Version": job['version'], "Cache-Control": "no-store"},
                            background=BackgroundTask(jobs.finish, job_id))

    return router
