"""Root API router assembling all operational endpoint modules."""

from fastapi import APIRouter

from app.api.routes import (
    consumption,
    dashboard,
    expiry,
    inventory,
    procurement,
    reference,
    reports,
    stockouts,
)

api_router = APIRouter()
api_router.include_router(dashboard.router)
api_router.include_router(reference.router)
api_router.include_router(inventory.router)
api_router.include_router(consumption.router)
api_router.include_router(stockouts.router)
api_router.include_router(expiry.router)
api_router.include_router(procurement.router)
api_router.include_router(reports.router)
