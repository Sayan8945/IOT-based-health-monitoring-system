"""FastAPI API router exports."""

from app.api.database import router as database_router
from app.api.devices import router as devices_router
from app.api.patients import router as patients_router
from app.api.readings import router as readings_router

__all__ = ["database_router", "devices_router", "patients_router", "readings_router"]
