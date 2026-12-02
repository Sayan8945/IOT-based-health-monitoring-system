"""Immutable runtime settings dataclass for the SmartHealth IoT backend."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

DEFAULT_CORS_ORIGINS: Tuple[str, ...] = (
    "https://vitalmonitor.vercel.app",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
)
DEFAULT_CORS_ORIGIN_REGEX = r"^https://[a-zA-Z0-9-]+\.vercel\.app$"


@dataclass(frozen=True)
class Settings:
    """Runtime settings for MongoDB, telemetry ingestion, ML normalization, and WebSockets."""

    api_url: str = "http://127.0.0.1:8000/api/readings"
    mongodb_uri: str = ""
    mongodb_db_name: str = "smarthealth_iot"
    mongodb_ttl_days: int = 15
    mongodb_timeout_ms: int = 5000
    device_auth_token: str = ""
    admin_api_token: str = ""
    ws_auth_token: str = ""
    cors_origins: Tuple[str, ...] = DEFAULT_CORS_ORIGINS
    cors_origin_regex: str = DEFAULT_CORS_ORIGIN_REGEX
    log_level: str = "INFO"
    ecg_adc_max: int = 4095
    ecg_mv_range: float = 3.3
    telemetry_history_maxlen: int = 100
    spo2_warning_threshold: float = 95.0
    spo2_critical_threshold: float = 90.0
    hr_high_threshold: float = 100.0
    hr_low_threshold: float = 60.0
    temp_high_threshold: float = 37.5
    temp_low_threshold: float = 35.5
