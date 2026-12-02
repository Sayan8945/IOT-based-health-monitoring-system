"""MongoDB document dataclasses, builders, and JSON serializers for telemetry & alerts."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.models.base import BaseDocumentModel


@dataclass
class VitalsDocument(BaseDocumentModel):
    """MongoDB document representation for a vitals_records telemetry entry."""

    device_id: str = "ESP32_001"
    patient_id: Optional[str] = None
    patient_name: Optional[str] = None
    session_id: Optional[str] = None
    device_status: str = "online"
    timestamp: str = ""
    latency_ms: float = 0.0
    heart_rate: Optional[float] = None
    spo2: Optional[float] = None
    temperature: Optional[float] = None
    leads_connected: bool = True
    ecg_lead_off: bool = False
    ecg_signal_quality: str = "Good"
    ecg_samples: List[float] = field(default_factory=list)
    sensors: Dict[str, bool] = field(default_factory=dict)
    anomaly_score: float = 0.0
    anomaly: bool = False
    prediction: Dict[str, Any] = field(default_factory=dict)
    alerts: List[Dict[str, str]] = field(default_factory=list)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    extra: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_ws_payload(
        cls,
        ws_payload: Dict[str, Any],
        created_at: datetime | None = None,
    ) -> "VitalsDocument":
        """Build a VitalsDocument from a normalized WebSocket telemetry payload."""
        ts = created_at or datetime.now(timezone.utc)
        leads_connected = bool(ws_payload.get("leads_connected", True))
        known_keys = {
            "device_id",
            "patient_id",
            "patient_name",
            "session_id",
            "device_status",
            "timestamp",
            "latency_ms",
            "heart_rate",
            "spo2",
            "temperature",
            "leads_connected",
            "ecg_lead_off",
            "ecg_signal_quality",
            "ecg_samples",
            "sensors",
            "anomaly_score",
            "anomaly",
            "prediction",
            "alerts",
            "created_at",
        }
        extra = {k: v for k, v in ws_payload.items() if k not in known_keys}
        return cls(
            device_id=str(ws_payload.get("device_id", "ESP32_001")),
            patient_id=ws_payload.get("patient_id"),
            patient_name=ws_payload.get("patient_name"),
            session_id=ws_payload.get("session_id"),
            device_status=str(ws_payload.get("device_status", "online")),
            timestamp=str(ws_payload.get("timestamp", "")),
            latency_ms=float(ws_payload.get("latency_ms", 0.0)),
            heart_rate=ws_payload.get("heart_rate"),
            spo2=ws_payload.get("spo2"),
            temperature=ws_payload.get("temperature"),
            leads_connected=leads_connected,
            ecg_lead_off=not leads_connected,
            ecg_signal_quality=str(ws_payload.get("ecg_signal_quality", "Good")),
            ecg_samples=list(ws_payload.get("ecg_samples", [])),
            sensors=dict(ws_payload.get("sensors", {})),
            anomaly_score=float(ws_payload.get("anomaly_score", 0.0)),
            anomaly=bool(ws_payload.get("anomaly", False)),
            prediction=dict(ws_payload.get("prediction", {})),
            alerts=[dict(a) for a in ws_payload.get("alerts", [])],
            created_at=ts,
            extra=extra,
        )

    def to_dict(self) -> Dict[str, Any]:
        """Serialize this vitals document into a MongoDB-ready dictionary."""
        data = asdict(self)
        extra = data.pop("extra", {})
        data.update(extra)
        return data


@dataclass
class AlertDocument(BaseDocumentModel):
    """MongoDB document representation for an alerts collection entry."""

    device_id: str
    timestamp: str
    patient_id: Optional[str] = None
    patient_name: Optional[str] = None
    session_id: Optional[str] = None
    severity: str = "warning"
    category: str = "Vitals"
    message: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> Dict[str, Any]:
        """Serialize this alert document into a MongoDB-ready dictionary."""
        return asdict(self)


def serialize_mongo_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Convert a MongoDB document into a JSON-safe dictionary."""
    clean: Dict[str, Any] = {}
    for key, value in doc.items():
        if key == "_id":
            clean["id"] = str(value)
        elif key == "created_at":
            continue
        elif isinstance(value, datetime):
            dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
            clean[key] = dt.isoformat()
        else:
            clean[key] = value
    return clean


def build_vitals_document(
    ws_payload: Dict[str, Any],
    created_at: datetime | None = None,
) -> Dict[str, Any]:
    """Build a vitals_records MongoDB document from a normalized telemetry payload."""
    return VitalsDocument.from_ws_payload(ws_payload, created_at=created_at).to_dict()


def build_alert_documents(
    device_id: str,
    timestamp_iso: str,
    alerts: List[Dict[str, str]],
    created_at: datetime | None = None,
    patient_id: Optional[str] = None,
    patient_name: Optional[str] = None,
    session_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Build MongoDB documents for the alerts collection."""
    ts = created_at or datetime.now(timezone.utc)
    return [
        AlertDocument(
            device_id=device_id,
            timestamp=timestamp_iso,
            patient_id=patient_id,
            patient_name=patient_name,
            session_id=session_id,
            severity=alert.get("severity", "warning"),
            category=alert.get("category", "Vitals"),
            message=alert.get("message", ""),
            created_at=ts,
        ).to_dict()
        for alert in alerts
    ]
