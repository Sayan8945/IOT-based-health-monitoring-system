"""Unit tests for consolidated domain dataclasses and document models in app.models."""

from __future__ import annotations

import dataclasses
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.core.config import Settings as ConfigSettings
from app.models import (
    AlertDocument,
    BaseDocumentModel,
    DeviceDocument,
    PatientDocument,
    SerialSample,
    Settings,
    VitalsDocument,
    build_alert_documents,
    build_device_document,
    build_patient_document,
    build_vitals_document,
    serialize_mongo_doc,
)
from bridge.base import BaseTelemetryBridge
from bridge.serial_bridge import SerialSample as BridgeSerialSample
from bridge.serial_bridge import SerialTelemetryBridge


def test_reexport_identity_and_dataclass_membership():
    """Re-exported classes in bridge.serial_bridge and core.config point to app.models classes."""
    assert BridgeSerialSample is SerialSample
    assert ConfigSettings is Settings

    for cls in (SerialSample, Settings, DeviceDocument, PatientDocument, VitalsDocument, AlertDocument):
        assert dataclasses.is_dataclass(cls)

    for doc_cls in (DeviceDocument, PatientDocument, VitalsDocument, AlertDocument):
        assert issubclass(doc_cls, BaseDocumentModel)

    assert issubclass(SerialTelemetryBridge, BaseTelemetryBridge)


def test_serial_sample_mutable_defaults_isolated():
    """Each SerialSample instance gets an independent ecg_values list."""
    first = SerialSample()
    second = SerialSample()
    first.ecg_values.append(0.45)

    assert first.ecg_values == [0.45]
    assert second.ecg_values == []
    assert first.leads_off_marker is False


def test_settings_dataclass_is_frozen():
    """Settings remains immutable after initialization."""
    cfg = Settings()
    assert cfg.mongodb_db_name == "smarthealth_iot"
    with pytest.raises(dataclasses.FrozenInstanceError):
        cfg.mongodb_db_name = "mutated"  # type: ignore[misc]


def test_device_document_dataclass_and_builder():
    """DeviceDocument isolates mutable metadata and backs build_device_document."""
    doc_a = DeviceDocument(device_id="ESP32_A")
    doc_b = DeviceDocument(device_id="ESP32_B")
    doc_a.metadata["ward"] = "ICU"

    assert doc_b.metadata == {}

    ts = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)
    built = build_device_document(
        device_id="ESP32_A",
        patient_name="Test Patient",
        location="Ward 1",
        now=ts,
    )
    assert built["device_id"] == "ESP32_A"
    assert built["patient_name"] == "Test Patient"
    assert built["registered_at"] == ts.isoformat()
    assert built["updated_at"] == ts


def test_vitals_and_alert_documents_preserve_payload_and_serialize():
    """VitalsDocument and AlertDocument preserve custom fields and serialize cleanly."""
    ts = datetime(2026, 11, 30, 12, 5, 0, tzinfo=timezone.utc)
    ws_payload = {
        "device_id": "ESP32_001",
        "device_status": "online",
        "timestamp": ts.isoformat(),
        "heart_rate": 74.0,
        "spo2": 98.5,
        "temperature": 36.8,
        "leads_connected": False,
        "ecg_samples": [0.01, -0.02],
        "sensors": {"pulse_oximeter": True, "temp_probe": True, "ecg": True},
        "custom_trace_tag": "lab-run",
    }

    vitals_doc = build_vitals_document(ws_payload, created_at=ts)
    assert vitals_doc["ecg_lead_off"] is True
    assert vitals_doc["created_at"] == ts
    assert vitals_doc["custom_trace_tag"] == "lab-run"
    assert "extra" not in vitals_doc

    serialized = serialize_mongo_doc({"_id": "abc123", **vitals_doc})
    assert serialized["id"] == "abc123"
    assert "created_at" not in serialized

    alert_docs = build_alert_documents(
        device_id="ESP32_001",
        timestamp_iso=ts.isoformat(),
        alerts=[{"severity": "critical", "category": "Vitals", "message": "Low SpO2"}],
        created_at=ts,
    )
    assert len(alert_docs) == 1
    assert alert_docs[0]["message"] == "Low SpO2"
    assert alert_docs[0]["created_at"] == ts


def test_app_models_imports_without_fastapi_or_pymongo():
    """Importing app.models does not pull in FastAPI or PyMongo for standalone bridge usage."""
    server_root = Path(__file__).resolve().parent.parent
    probe = (
        "import sys; import app.models; "
        "assert 'fastapi' not in sys.modules; "
        "assert 'pymongo' not in sys.modules"
    )
    res = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=str(server_root),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr


def test_abstract_base_classes_and_schema_exports():
    """BaseDocumentModel and BaseTelemetryBridge are abstract, and prediction schema exports cleanly."""
    from app.schemas import TelemetryEvaluationRequest

    with pytest.raises(TypeError):
        BaseDocumentModel()  # type: ignore[abstract]

    with pytest.raises(TypeError):
        BaseTelemetryBridge()  # type: ignore[abstract]

    req = TelemetryEvaluationRequest(heart_rate=74.0, spo2=98.2, temperature=36.8)
    assert req.heart_rate == 74.0
