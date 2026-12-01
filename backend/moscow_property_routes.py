"""Existing Moscow real estate stock, independent of construction collectors."""
from fastapi import APIRouter, Query

from backend.moscow_property_service import MoscowPropertyService


def create_router(context, call):
    router = APIRouter()
    service = MoscowPropertyService(context)

    @router.get("/api/v1/moscow-property")
    def report(district: str | None = Query(default=None, max_length=80)):
        return call(service.report, district, scope="Moscow property")

    return router
