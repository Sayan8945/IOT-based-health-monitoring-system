"""Tests for production Railway configuration, CORS policy, health endpoint, and URL normalization."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import build_cors_kwargs, create_app
from bridge.serial_bridge import (
    DEFAULT_API_URL,
    SerialTelemetryBridge,
    derive_status_url,
    get_default_api_url,
    normalize_readings_url,
)


def test_default_cors_allows_vercel_and_local_dev(monkeypatch):
    """Default CORS policy allows vitalmonitor.vercel.app, Vercel previews, and localhost."""
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    monkeypatch.delenv("CORS_ORIGIN_REGEX", raising=False)

    settings = get_settings()
    cors_kwargs = build_cors_kwargs(settings)

    assert "https://vitalmonitor.vercel.app" in cors_kwargs["allow_origins"]
    assert "http://localhost:5173" in cors_kwargs["allow_origins"]
    assert cors_kwargs["allow_credentials"] is True
    assert "allow_origin_regex" in cors_kwargs

    test_app = create_app()
    with TestClient(test_app) as client:
        res = client.options(
            "/api/health",
            headers={
                "Origin": "https://vitalmonitor-git-preview.vercel.app",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert res.status_code == 200
        assert (
            res.headers.get("access-control-allow-origin")
            == "https://vitalmonitor-git-preview.vercel.app"
        )


def test_explicit_cors_origins_and_wildcard_behavior(monkeypatch):
    """Explicit CORS_ORIGINS locks origins and wildcard disables allow_credentials."""
    monkeypatch.setenv("CORS_ORIGINS", "https://vitalmonitor.vercel.app/")
    monkeypatch.delenv("CORS_ORIGIN_REGEX", raising=False)
    strict_settings = get_settings()
    strict_kwargs = build_cors_kwargs(strict_settings)
    assert strict_kwargs["allow_origins"] == ["https://vitalmonitor.vercel.app"]
    assert strict_kwargs["allow_credentials"] is True
    assert "allow_origin_regex" not in strict_kwargs

    monkeypatch.setenv("CORS_ORIGINS", "*")
    wildcard_settings = get_settings()
    wildcard_kwargs = build_cors_kwargs(wildcard_settings)
    assert wildcard_kwargs["allow_origins"] == ["*"]
    assert wildcard_kwargs["allow_credentials"] is False


def test_health_endpoint_reports_production_fields():
    """GET /api/health returns database, ml_ready, and ws_clients status."""
    test_app = create_app()
    with TestClient(test_app) as client:
        res = client.get("/api/health")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "healthy"
        assert data["database"] in {"connected", "in-memory"}
        assert isinstance(data["ml_ready"], bool)
        assert isinstance(data["ws_clients"], int)


def test_serial_bridge_normalizes_railway_urls():
    """Bare or full Railway URLs normalize cleanly to /api/readings and /status endpoints."""
    assert (
        normalize_readings_url("smarthealth-backend.up.railway.app")
        == "https://smarthealth-backend.up.railway.app/api/readings"
    )
    assert (
        normalize_readings_url("https://smarthealth-backend.up.railway.app/")
        == "https://smarthealth-backend.up.railway.app/api/readings"
    )
    assert (
        normalize_readings_url("127.0.0.1:8000")
        == "http://127.0.0.1:8000/api/readings"
    )
    assert (
        normalize_readings_url("https://smarthealth-backend.up.railway.app/api/readings/latest")
        == "https://smarthealth-backend.up.railway.app/api/readings"
    )
    assert (
        derive_status_url("https://smarthealth-backend.up.railway.app", "ESP32_001")
        == "https://smarthealth-backend.up.railway.app/api/devices/ESP32_001/status"
    )


def test_serial_bridge_reads_api_url_from_env(monkeypatch):
    """serial_bridge defaults to API_URL from env/.env without hardcoding remote URLs."""
    monkeypatch.delenv("API_URL", raising=False)
    assert get_default_api_url() == DEFAULT_API_URL
    assert normalize_readings_url("") == DEFAULT_API_URL
    assert SerialTelemetryBridge().api_url == DEFAULT_API_URL

    monkeypatch.setenv("API_URL", "custom-backend.up.railway.app")
    assert get_default_api_url() == "custom-backend.up.railway.app"
    assert normalize_readings_url("") == "https://custom-backend.up.railway.app/api/readings"
    assert SerialTelemetryBridge().api_url == "https://custom-backend.up.railway.app/api/readings"
