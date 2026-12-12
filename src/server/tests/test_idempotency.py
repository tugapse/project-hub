"""Tests for Main server ETag/If-None-Match and X-Idempotency-Key support."""

import pytest
from fastapi.testclient import TestClient

import server.main as main_mod
import server.security as security_mod
from server.services.auth import AuthStore
from server.services.database import DatabaseRegistry
from server.services.sync import SyncManager


@pytest.fixture
def authed_client(tmp_path, monkeypatch):
    auth = AuthStore(tmp_path / "auth.json")
    auth.load()
    user = auth.add_user("alice", "password123")
    raw_token, _ = auth.issue_token(user.id, "api", "Shadow (think)")
    registry = DatabaseRegistry(tmp_path)
    sm = SyncManager(registry)
    registry.set_mutation_callback(sm.record_mutation)

    monkeypatch.setattr(security_mod, "auth_store", auth)
    monkeypatch.setattr(security_mod, "databases", registry)
    monkeypatch.setattr(security_mod, "sync_manager", sm)
    monkeypatch.setattr(main_mod, "auth_store", auth)
    monkeypatch.setattr(main_mod, "databases", registry)
    monkeypatch.setattr(main_mod, "sync_manager", sm)

    client = TestClient(main_mod.app)
    headers = {"Authorization": f"Bearer {raw_token}"}
    return client, headers


def test_projects_etag_and_304(authed_client):
    client, headers = authed_client

    r1 = client.get("/api/projects", headers=headers)
    assert r1.status_code == 200
    etag1 = r1.headers.get("ETag")
    assert etag1

    r2 = client.get("/api/projects", headers={**headers, "If-None-Match": etag1})
    assert r2.status_code == 304
    assert r2.headers.get("ETag") == etag1

    # Mutate -> ETag changes and 200 is returned.
    created = client.post("/api/projects", json={"name": "Alpha"}, headers=headers)
    assert created.status_code == 201

    r3 = client.get("/api/projects", headers={**headers, "If-None-Match": etag1})
    assert r3.status_code == 200
    etag2 = r3.headers.get("ETag")
    assert etag2 and etag2 != etag1


def test_idempotency_key_prevents_duplicate_create(authed_client):
    client, headers = authed_client
    key = "op-create-proj-1"

    r1 = client.post(
        "/api/projects",
        json={"id": "p-100", "name": "Idempotent Project"},
        headers={**headers, "X-Idempotency-Key": key},
    )
    assert r1.status_code == 201

    # Replaying the exact same key returns cached 201 without creating a duplicate or 409.
    r2 = client.post(
        "/api/projects",
        json={"id": "p-100", "name": "Idempotent Project"},
        headers={**headers, "X-Idempotency-Key": key},
    )
    assert r2.status_code == 201
    assert r2.json()["id"] == "p-100"

    projects = client.get("/api/projects", headers=headers).json()
    assert len(projects) == 1

    # Same for task creation.
    tkey = "op-create-task-1"
    t1 = client.post(
        "/api/projects/p-100/columns/todo/tasks",
        json={"id": 42, "content": "Ship sync"},
        headers={**headers, "X-Idempotency-Key": tkey},
    )
    assert t1.status_code == 201
    t2 = client.post(
        "/api/projects/p-100/columns/todo/tasks",
        json={"id": 42, "content": "Ship sync"},
        headers={**headers, "X-Idempotency-Key": tkey},
    )
    assert t2.status_code == 201
    assert t2.json()["id"] == 42

    proj = client.get("/api/projects/p-100", headers=headers).json()
    todo = next(c for c in proj["columns"] if c["id"] == "todo")
    assert len(todo["tasks"]) == 1
