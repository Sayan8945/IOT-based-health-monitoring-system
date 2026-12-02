"""MongoDB collection definitions and index initialization."""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

VITALS_COLLECTION = "vitals_records"
DEVICES_COLLECTION = "devices"
ALERTS_COLLECTION = "alerts"
PATIENTS_COLLECTION = "patients"


def get_vitals_collection(db: Any) -> Any:
    """Return the time-series vitals_records collection."""
    return db[VITALS_COLLECTION]


def get_devices_collection(db: Any) -> Any:
    """Return the registered ESP32 devices collection."""
    return db[DEVICES_COLLECTION]


def get_alerts_collection(db: Any) -> Any:
    """Return the clinical/ML alerts collection."""
    return db[ALERTS_COLLECTION]


def get_patients_collection(db: Any) -> Any:
    """Return the clinical patients registry collection."""
    return db[PATIENTS_COLLECTION]


async def _ensure_ttl_index(
    db: Any, col_name: str, index_name: str, ttl_seconds: int
) -> None:
    """Create a TTL index or alter expireAfterSeconds cleanly via collMod when changed."""
    col = db[col_name]
    if hasattr(col, "index_information"):
        try:
            existing = await col.index_information()
            if isinstance(existing, dict) and index_name in existing:
                current_ttl = existing[index_name].get("expireAfterSeconds")
                if current_ttl != ttl_seconds and hasattr(db, "command"):
                    await db.command(
                        {
                            "collMod": col_name,
                            "index": {
                                "name": index_name,
                                "expireAfterSeconds": ttl_seconds,
                            },
                        }
                    )
                    logger.info(
                        "Updated TTL index %s.%s to %ds",
                        col_name,
                        index_name,
                        ttl_seconds,
                    )
                return
        except Exception as exc:
            logger.debug("TTL collMod check skipped for %s.%s: %s", col_name, index_name, exc)

    await col.create_index(
        [("created_at", 1)],
        expireAfterSeconds=ttl_seconds,
        name=index_name,
    )


async def ensure_indexes(db: Any, ttl_days: int = 15) -> None:
    """Create compound query indexes and 15-day TTL indexes idempotently."""
    ttl_seconds = max(1, ttl_days) * 86400

    vitals = get_vitals_collection(db)
    await vitals.create_index([("device_id", 1), ("created_at", -1)], name="idx_device_created")
    await vitals.create_index([("patient_id", 1), ("created_at", -1)], name="idx_vitals_patient_created")
    await vitals.create_index([("session_id", 1), ("created_at", -1)], name="idx_vitals_session_created")
    await _ensure_ttl_index(db, VITALS_COLLECTION, "idx_vitals_ttl", ttl_seconds)

    devices = get_devices_collection(db)
    await devices.create_index([("device_id", 1)], unique=True, name="idx_device_id_unique")

    alerts = get_alerts_collection(db)
    await alerts.create_index([("device_id", 1), ("created_at", -1)], name="idx_alerts_device_created")
    await alerts.create_index([("patient_id", 1), ("created_at", -1)], name="idx_alerts_patient_created")
    await _ensure_ttl_index(db, ALERTS_COLLECTION, "idx_alerts_ttl", ttl_seconds)

    patients = get_patients_collection(db)
    await patients.create_index([("patient_id", 1)], unique=True, name="idx_patient_id_unique")
    await patients.create_index([("status", 1), ("updated_at", -1)], name="idx_patients_status_updated")
    await patients.create_index([("device_id", 1)], name="idx_patients_device_id")
    logger.info("MongoDB indexes ensured (TTL=%d days)", ttl_days)
