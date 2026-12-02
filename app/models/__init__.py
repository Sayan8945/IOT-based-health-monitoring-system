"""Domain dataclasses and MongoDB document model helpers."""

from app.models.base import BaseDocumentModel
from app.models.device import DeviceDocument, build_device_document
from app.models.health_reading import (
    AlertDocument,
    VitalsDocument,
    build_alert_documents,
    build_vitals_document,
    serialize_mongo_doc,
)
from app.models.patient import (
    PatientDocument,
    build_patient_document,
    generate_patient_id,
    generate_session_id,
)
from app.models.serial_sample import SerialSample
from app.models.settings import (
    DEFAULT_CORS_ORIGIN_REGEX,
    DEFAULT_CORS_ORIGINS,
    Settings,
)

__all__ = [
    "AlertDocument",
    "BaseDocumentModel",
    "DEFAULT_CORS_ORIGIN_REGEX",
    "DEFAULT_CORS_ORIGINS",
    "DeviceDocument",
    "PatientDocument",
    "SerialSample",
    "Settings",
    "VitalsDocument",
    "build_alert_documents",
    "build_device_document",
    "build_patient_document",
    "build_vitals_document",
    "generate_patient_id",
    "generate_session_id",
    "serialize_mongo_doc",
]
