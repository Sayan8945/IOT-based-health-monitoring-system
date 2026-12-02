"""FastAPI Application Entrypoint for IoT Health Monitoring Telemetry Server."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any, Dict

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.database import router as database_router
from app.api.devices import router as devices_router
from app.api.patients import router as patients_router
from app.api.readings import router as readings_router
from app.core.config import Settings, get_settings
from app.database.connection import get_db_manager
from app.services.patient_service import PatientService
from app.services.reading_service import ReadingService
from app.websocket.manager import get_ws_manager

logger = logging.getLogger(__name__)

try:
    from app.api.predictions import router as predictions_router
    from app.services.prediction_service import PredictionService
except ImportError as exc:
    predictions_router = None
    PredictionService = None
    logger.warning("ML predictions router disabled (missing dependencies): %s", exc)


def _configure_logging(level_name: str) -> None:
    """Configure stdout logging if no root handlers are initialized yet."""
    level = getattr(logging, level_name, logging.INFO)
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=level,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        )
    else:
        logging.getLogger().setLevel(level)


def build_cors_kwargs(settings: Settings) -> Dict[str, Any]:
    """Build spec-compliant CORSMiddleware keyword arguments from settings."""
    if "*" in settings.cors_origins:
        return {
            "allow_origins": ["*"],
            "allow_credentials": False,
            "allow_methods": ["*"],
            "allow_headers": ["*"],
        }

    kwargs: Dict[str, Any] = {
        "allow_origins": list(settings.cors_origins),
        "allow_credentials": True,
        "allow_methods": ["*"],
        "allow_headers": ["*"],
    }
    if settings.cors_origin_regex:
        kwargs["allow_origin_regex"] = settings.cors_origin_regex
    return kwargs


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize MongoDB, ML artifacts, reading state, and WebSocket manager."""
    db_manager = get_db_manager()
    await db_manager.connect()
    if PredictionService is not None:
        PredictionService.get_instance()
    PatientService.get_instance()
    ReadingService.get_instance()
    get_ws_manager()
    try:
        yield
    finally:
        await db_manager.disconnect()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()
    _configure_logging(settings.log_level)

    application = FastAPI(
        title="SmartHealth IoT Telemetry Server",
        description="Real-time IoT telemetry ingestion, clinical threshold evaluation, and ML anomaly inference.",
        version="1.0.0",
        lifespan=lifespan,
    )

    application.add_middleware(CORSMiddleware, **build_cors_kwargs(settings))

    if predictions_router is not None:
        application.include_router(predictions_router)
    application.include_router(readings_router)
    application.include_router(devices_router)
    application.include_router(patients_router)
    application.include_router(database_router)

    @application.get("/", tags=["Health Check"])
    @application.get("/api/health", tags=["Health Check"])
    async def root():
        """Server status health check."""
        cfg = get_settings()
        db_connected = get_db_manager().is_connected
        return {
            "status": "healthy",
            "service": "SmartHealth IoT Telemetry & ML Ingestion Server",
            "version": "1.0.0",
            "database": "connected" if db_connected else "in-memory",
            "ml_ready": PredictionService is not None,
            "ws_clients": get_ws_manager().active_count,
            "thresholds": {
                "hr_low": cfg.hr_low_threshold,
                "hr_high": cfg.hr_high_threshold,
                "spo2_warning": cfg.spo2_warning_threshold,
                "spo2_critical": cfg.spo2_critical_threshold,
                "temp_low": cfg.temp_low_threshold,
                "temp_high": cfg.temp_high_threshold,
            },
        }

    return application


app = create_app()
