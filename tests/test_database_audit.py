"""Tests for Database Audit endpoints, 15-day TTL migration, partial search, and devices API."""

from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, List
import pytest
from fastapi.testclient import TestClient

from app.api.devices import clear_memory_devices
from app.core.config import get_settings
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
        info: Dict[str, Any] = {}
        for idx in self.indexes:
            entry: Dict[str, Any] = {"key": idx.get("keys")}
            if "expireAfterSeconds" in idx:
                entry["expireAfterSeconds"] = idx["expireAfterSeconds"]
            info[idx.get("name", "idx")] = entry
        return info

    async def count_documents(self, query: Dict[str, Any]) -> int:
        return sum(1 for d in self.docs if self._matches(d, query))

    @classmethod
    def _matches(cls, doc: Dict[str, Any], query: Dict[str, Any]) -> bool:
        for k, v in query.items():
            if k == "$and":
                if not all(cls._matches(doc, sub) for sub in v):
                    return False
            elif k == "$or":
                if not any(cls._matches(doc, sub) for sub in v):
                    return False
            elif isinstance(v, dict) and "$regex" in v:
                flags = re.IGNORECASE if "i" in v.get("$options", "") else 0
                if not re.search(v["$regex"], str(doc.get(k) or ""), flags):
                    return False
            elif doc.get(k) != v:
                return False
        return True

    async def insert_one(self, doc: Dict[str, Any]) -> None:
        stored = dict(doc)
        stored.setdefault("_id", f"oid-{len(self.docs) + 1}")
        self.docs.append(stored)

    async def insert_many(self, docs: List[Dict[str, Any]]) -> None:
        for doc in docs:
            await self.insert_one(doc)

    async def find_one(self, query: Dict[str, Any], sort: List[tuple] | None = None) -> Dict[str, Any] | None:
        matches = [d for d in self.docs if self._matches(d, query)]
        if not matches:
            return None
        if sort:
            key, direction = sort[0]
            matches.sort(key=lambda d: str(d.get(key, "")), reverse=(direction < 0))
        return dict(matches[0])

    def find(self, query: Dict[str, Any]) -> _FakeAsyncCursor:
        matches = [dict(d) for d in self.docs if self._matches(d, query)]
        return _FakeAsyncCursor(matches)

    async def update_one(self, query: Dict[str, Any], update: Dict[str, Any], upsert: bool = False) -> None:
        target = next((d for d in self.docs if self._matches(d, query)), None)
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
            if self._matches(doc, query):
                self.docs.pop(i)
                return _FakeResult(1)
        return _FakeResult(0)

    async def delete_many(self, query: Dict[str, Any]) -> _FakeResult:
        kept = [d for d in self.docs if not self._matches(d, query)]
        deleted = len(self.docs) - len(kept)
        self.docs = kept
        return _FakeResult(deleted)


class _FakeAuditDatabase:
    def __init__(self) -> None:
        self.commands: List[Dict[str, Any]] = []
        self._collections = {
            PATIENTS_COLLECTION: _FakeAuditCollection(),
            DEVICES_COLLECTION: _FakeAuditCollection(),
            VITALS_COLLECTION: _FakeAuditCollection(),
            ALERTS_COLLECTION: _FakeAuditCollection(),
        }

    def __getitem__(self, name: str) -> _FakeAuditCollection:
        return self._collections[name]

    async def command(self, cmd: Dict[str, Any]) -> Dict[str, Any]:
        self.commands.append(cmd)
        if "collMod" in cmd and "index" in cmd:
            col = self._collections[cmd["collMod"]]
            idx_name = cmd["index"]["name"]
            new_ttl = cmd["index"]["expireAfterSeconds"]
            for idx in col.indexes:
                if idx.get("name") == idx_name:
                    idx["expireAfterSeconds"] = new_ttl
        return {"ok": 1}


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


def test_default_ttl_is_15_days_and_migrates_existing_ttl(monkeypatch):
    """Settings default TTL to 15 days and ensure_indexes alters 30d TTL cleanly via collMod."""
    monkeypatch.delenv("MONGODB_TTL_DAYS", raising=False)
    assert get_settings().mongodb_ttl_days == 15

    fake_db = _FakeAuditDatabase()
    asyncio.run(ensure_indexes(fake_db, ttl_days=30))
    assert fake_db[VITALS_COLLECTION].indexes[3]["expireAfterSeconds"] == 30 * 86400

    asyncio.run(ensure_indexes(fake_db, ttl_days=15))
    assert any(
        c.get("collMod") == VITALS_COLLECTION and c["index"]["expireAfterSeconds"] == 15 * 86400
        for c in fake_db.commands
    )
    info = asyncio.run(fake_db[VITALS_COLLECTION].index_information())
    assert info["idx_vitals_ttl"]["expireAfterSeconds"] == 15 * 86400


def test_database_audit_summary_partial_search_and_device_add(client):
    """Audit supports partial/relatable search, POST /api/devices creation, and active delete guard."""
    fake_db = _FakeAuditDatabase()
    asyncio.run(ensure_indexes(fake_db))
    get_db_manager().attach_database(fake_db)

    client.post(
        "/api/patients",
        json={"patient_id": "PT-AUD-99", "name": "Audit Patient", "age": 50, "ward": "Cardiology", "bed": "A1", "device_id": "ESP32_AUD"},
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
    added = client.post(
        "/api/devices",
        json={"device_id": "ESP32_LAB_02", "location": "ICU Bay 3", "firmware_version": "1.1.0"},
    )
    assert added.status_code == 201
    assert added.json()["device_id"] == "ESP32_LAB_02"
    assert added.json()["location"] == "ICU Bay 3"

    summary = client.get("/api/database/summary")
    assert summary.status_code == 200
    data = summary.json()
    assert data["database_mode"] == "mongodb"
    assert data["connected"] is True
    assert data["collections"]["patients"]["count"] == 1
    assert data["collections"]["devices"]["count"] == 2
    assert data["collections"]["vitals_records"]["count"] == 1

    # Partial and relatable matching without typing full ID
    partial_pat = client.get("/api/database/records/vitals_records?patient_id=aud").json()
    assert partial_pat["count"] == 1
    rec = partial_pat["records"][0]
    assert "ecg_samples" not in rec
    assert rec["ecg_sample_count"] == 8
    assert rec["patient_id"] == "PT-AUD-99"

    relatable_dev = client.get("/api/database/records/devices?search=bay%20lab").json()
    assert relatable_dev["count"] == 1
    assert relatable_dev["records"][0]["device_id"] == "ESP32_LAB_02"

    # Active assigned device cannot be deleted
    conflict = client.delete("/api/devices/ESP32_AUD")
    assert conflict.status_code == 409

    # Unbound device can be removed cleanly
    deleted = client.delete("/api/devices/ESP32_LAB_02")
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "deleted"
    assert client.delete("/api/devices/ESP32_LAB_02").status_code == 404
