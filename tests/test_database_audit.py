"""Tests for Database Audit endpoints, index verification, and safe device deletion."""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List
import pytest
from fastapi.testclient import TestClient

from app.api.devices import clear_memory_devices
from app.database.collections import (
    ALERTS_COLLECTION,
    DEVICES_COLLECTION,
    PATIENTS_COLLECTION,
    VITALS_COLLECTION,
    ensure_indexes,
)
from app.database.connection import get_db_manager
from app.main import app
from app.services.patient_service import PatientService
from app.services.reading_service import ReadingService


class _FakeResult:
    def __init__(self, deleted_count: int) -> None:
        self.deleted_count = deleted_count


class _FakeAsyncCursor:
    def __init__(self, docs: List[Dict[str, Any]]) -> None:
        self._docs = list(docs)

    def sort(self, key: str, direction: int) -> "_FakeAsyncCursor":
        self._docs.sort(key=lambda d: str(d.get(key, "")), reverse=(direction < 0))
        return self

    def limit(self, count: int) -> "_FakeAsyncCursor":
        self._docs = self._docs[:count]
        return self

    async def to_list(self, length: int = 100) -> List[Dict[str, Any]]:
        return self._docs[:length]


class _FakeAuditCollection:
    def __init__(self) -> None:
        self.docs: List[Dict[str, Any]] = []
        self.indexes: List[Dict[str, Any]] = []

    async def create_index(self, keys: Any, **kwargs: Any) -> str:
        name = kwargs.get("name", "idx")
        self.indexes.append({"keys": keys, **kwargs})
        return name

    async def index_information(self) -> Dict[str, Any]:
        return {idx.get("name", "idx"): {"key": idx.get("keys")} for idx in self.indexes}

    async def count_documents(self, query: Dict[str, Any]) -> int:
        return sum(1 for d in self.docs if all(d.get(k) == v for k, v in query.items()))

    async def insert_one(self, doc: Dict[str, Any]) -> None:
        stored = dict(doc)
        stored.setdefault("_id", f"oid-{len(self.docs) + 1}")
        self.docs.append(stored)

    async def insert_many(self, docs: List[Dict[str, Any]]) -> None:
        for doc in docs:
            await self.insert_one(doc)

    async def find_one(self, query: Dict[str, Any], sort: List[tuple] | None = None) -> Dict[str, Any] | None:
        matches = [d for d in self.docs if all(d.get(k) == v for k, v in query.items())]
        if not matches:
            return None
        if sort:
            key, direction = sort[0]
            matches.sort(key=lambda d: str(d.get(key, "")), reverse=(direction < 0))
        return dict(matches[0])

    def find(self, query: Dict[str, Any]) -> _FakeAsyncCursor:
        matches = [dict(d) for d in self.docs if all(d.get(k) == v for k, v in query.items())]
        return _FakeAsyncCursor(matches)

    async def update_one(self, query: Dict[str, Any], update: Dict[str, Any], upsert: bool = False) -> None:
        target = next((d for d in self.docs if all(d.get(k) == v for k, v in query.items())), None)
        if target is None:
            if not upsert:
                return
            target = {"_id": f"oid-{len(self.docs) + 1}", **query}
            for k, v in update.get("$setOnInsert", {}).items():
                target.setdefault(k, v)
            self.docs.append(target)
        for k, v in update.get("$set", {}).items():
            target[k] = v

    async def delete_one(self, query: Dict[str, Any]) -> _FakeResult:
        for i, doc in enumerate(self.docs):
            if all(doc.get(k) == v for k, v in query.items()):
                self.docs.pop(i)
                return _FakeResult(1)
        return _FakeResult(0)

    async def delete_many(self, query: Dict[str, Any]) -> _FakeResult:
        kept = [d for d in self.docs if not all(d.get(k) == v for k, v in query.items())]
        deleted = len(self.docs) - len(kept)
        self.docs = kept
        return _FakeResult(deleted)


class _FakeAuditDatabase:
    def __init__(self) -> None:
        self._collections = {
            PATIENTS_COLLECTION: _FakeAuditCollection(),
            DEVICES_COLLECTION: _FakeAuditCollection(),
            VITALS_COLLECTION: _FakeAuditCollection(),
            ALERTS_COLLECTION: _FakeAuditCollection(),
        }

    def __getitem__(self, name: str) -> _FakeAuditCollection:
        return self._collections[name]


@pytest.fixture(autouse=True)
def reset_state():
    clear_memory_devices()
    PatientService.get_instance().clear_state()
    ReadingService.get_instance().clear_history()
    get_db_manager().attach_database(None)
    yield
    clear_memory_devices()
    PatientService.get_instance().clear_state()
    ReadingService.get_instance().clear_history()
    get_db_manager().attach_database(None)


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def test_database_audit_summary_records_and_safe_device_delete(client):
    """Database audit summarizes counts, truncates ECG samples cleanly, and guards active deletions."""
    fake_db = _FakeAuditDatabase()
    asyncio.run(ensure_indexes(fake_db, ttl_days=30))
    get_db_manager().attach_database(fake_db)

    client.post(
        "/api/patients",
        json={"patient_id": "PT-AUD", "name": "Audit Patient", "age": 50, "ward": "Ward 1", "bed": "A1", "device_id": "ESP32_AUD"},
    )
    client.post(
        "/api/readings",
        json={
            "device_id": "ESP32_AUD",
            "heart_rate": 80.0,
            "spo2": 97.0,
            "temperature": 36.9,
            "ecg_samples": [0.1, 0.2, 0.8, -0.2, 0.1, 0.0, 0.02, 0.05],
        },
    )
    client.post("/api/devices/register", json={"device_id": "ESP32_STRAY_TEST"})

    summary = client.get("/api/database/summary")
    assert summary.status_code == 200
    data = summary.json()
    assert data["database_mode"] == "mongodb"
    assert data["connected"] is True
    assert data["collections"]["patients"]["count"] == 1
    assert data["collections"]["devices"]["count"] == 2
    assert data["collections"]["vitals_records"]["count"] == 1
    assert "idx_patient_id_unique" in data["collections"]["patients"]["indexes"]
    assert "idx_vitals_patient_created" in data["collections"]["vitals_records"]["indexes"]

    vitals_audit = client.get("/api/database/records/vitals_records?patient_id=PT-AUD").json()
    assert vitals_audit["count"] == 1
    rec = vitals_audit["records"][0]
    assert "ecg_samples" not in rec
    assert rec["ecg_sample_count"] == 8
    assert len(rec["ecg_preview_mv"]) == 5
    assert rec["patient_id"] == "PT-AUD"

    # Active assigned device cannot be deleted
    conflict = client.delete("/api/devices/ESP32_AUD")
    assert conflict.status_code == 409

    # Stray unbound test device can be removed cleanly
    deleted = client.delete("/api/devices/ESP32_STRAY_TEST")
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "deleted"
    assert client.delete("/api/devices/ESP32_STRAY_TEST").status_code == 404
