"""End-to-end tests for Main <-> Shadow synchronization."""

import httpx
import pytest
from fastapi.testclient import TestClient

import server.main as main_mod
import server.security as security_mod
from server.entities.dto import ProjectCreate, TaskCreate, TaskPatch
from server.services.auth import AuthStore
from server.services.database import DatabaseRegistry, ProjectsDatabase
from server.services.sync import RemoteSyncClient, SyncConfig, SyncEngine, SyncManager, SyncStatus, SyncStore


class _SwitchableMainTransport(httpx.BaseTransport):
    """Forwards httpx requests to an in-process FastAPI TestClient, or raises ConnectError when offline."""

    def __init__(self, test_client: TestClient):
        self.test_client = test_client
        self.online = True

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if not self.online:
            raise httpx.ConnectError("Simulated network outage")
        path = request.url.path
        if request.url.query:
            path = f"{path}?{request.url.query.decode('utf-8')}"
        resp = self.test_client.request(
            method=request.method,
            url=path,
            headers=dict(request.headers),
            content=request.content,
        )
        return httpx.Response(
            status_code=resp.status_code,
            headers=dict(resp.headers),
            content=resp.content,
            request=request,
        )


@pytest.fixture
def main_and_shadow(tmp_path, monkeypatch):
    # --- Main server ---
    main_dir = tmp_path / "main"
    main_auth = AuthStore(main_dir / "auth.json")
    main_auth.load()
    main_user = main_auth.add_user("fabio", "secret123")
    raw_token, _ = main_auth.issue_token(main_user.id, "api", "Shadow (think)")
    main_registry = DatabaseRegistry(main_dir)
    main_sm = SyncManager(main_registry)
    main_registry.set_mutation_callback(main_sm.record_mutation)

    monkeypatch.setattr(security_mod, "auth_store", main_auth)
    monkeypatch.setattr(security_mod, "databases", main_registry)
    monkeypatch.setattr(security_mod, "sync_manager", main_sm)
    monkeypatch.setattr(main_mod, "auth_store", main_auth)
    monkeypatch.setattr(main_mod, "databases", main_registry)
    monkeypatch.setattr(main_mod, "sync_manager", main_sm)

    main_client = TestClient(main_mod.app)
    main_db = main_registry.get(main_user.id)
    transport = _SwitchableMainTransport(main_client)

    # --- Shadow instance (separate storage directory) ---
    shadow_dir = tmp_path / "shadow" / "users" / main_user.id
    shadow_store = SyncStore(shadow_dir / "sync")
    shadow_store.save_config(
        SyncConfig(
            remote_url="http://main.local",
            token=raw_token,
            device_name="Shadow (think)",
        )
    )

    engine_holder = {}

    def on_shadow_mutation(meta: dict):
        engine_holder["engine"].enqueue_mutation(meta)

    shadow_db = ProjectsDatabase(shadow_dir, on_mutation=on_shadow_mutation)
    shadow_db.load_from_disk()
    shadow_engine = SyncEngine(
        user_id=main_user.id,
        database=shadow_db,
        store=shadow_store,
        client_factory=lambda cfg: RemoteSyncClient(cfg.remote_url, cfg.token, transport=transport),
    )
    engine_holder["engine"] = shadow_engine

    return {
        "main_db": main_db,
        "main_client": main_client,
        "main_headers": {"Authorization": f"Bearer {raw_token}"},
        "shadow_db": shadow_db,
        "shadow_engine": shadow_engine,
        "transport": transport,
    }


def test_offline_queue_and_reconnect_sync(main_and_shadow):
    main_db: ProjectsDatabase = main_and_shadow["main_db"]
    shadow_db: ProjectsDatabase = main_and_shadow["shadow_db"]
    engine: SyncEngine = main_and_shadow["shadow_engine"]
    transport: _SwitchableMainTransport = main_and_shadow["transport"]

    # Seed project on Main and do initial pull into Shadow.
    proj = main_db.create_project(ProjectCreate(id="p1", name="Core"))
    _, task = main_db.create_task("p1", "todo", TaskCreate(id=1, content="Initial task"))

    snap = engine.sync_once()
    assert snap.status == SyncStatus.SYNCED
    assert len(shadow_db.get_projects()) == 1
    assert shadow_db.get_project("p1").columns[0].tasks[0].content == "Initial task"

    # Go offline on Shadow, create a new task and update existing one.
    transport.online = False
    shadow_db.create_task("p1", "todo", TaskCreate(id=2, content="Offline task"))
    shadow_db.update_task("p1", task.id, TaskPatch(description="Edited while offline"))

    offline_snap = engine.sync_once()
    assert offline_snap.status == SyncStatus.OFFLINE
    assert offline_snap.pending_count == 2

    # Meanwhile, Main creates another task while Shadow is offline.
    main_db.create_task("p1", "todo", TaskCreate(id=3, content="Main task"))

    # Reconnect -> Shadow pushes its 2 ops and pulls Main's task #3.
    transport.online = True
    synced_snap = engine.sync_once()
    assert synced_snap.status == SyncStatus.SYNCED
    assert synced_snap.pending_count == 0
    assert synced_snap.conflict_count == 0

    main_ids = {t.id for t in main_db.get_project("p1").columns[0].tasks}
    shadow_ids = {t.id for t in shadow_db.get_project("p1").columns[0].tasks}
    assert main_ids == {1, 2, 3}
    assert shadow_ids == {1, 2, 3}

    # Main history recorded the Shadow's token label as author.
    ops = main_db.history.list_operations(limit=10)
    assert any(op.author.label == "Shadow (think)" for op in ops)


def test_disjoint_concurrent_edits_auto_merge(main_and_shadow):
    main_db: ProjectsDatabase = main_and_shadow["main_db"]
    shadow_db: ProjectsDatabase = main_and_shadow["shadow_db"]
    engine: SyncEngine = main_and_shadow["shadow_engine"]
    transport: _SwitchableMainTransport = main_and_shadow["transport"]

    main_db.create_project(ProjectCreate(id="p1", name="MergeTest"))
    main_db.create_task("p1", "todo", TaskCreate(id=10, content="Task A", description="Base desc"))
    assert engine.sync_once().status == SyncStatus.SYNCED

    # Offline edit on Shadow changes description; Main changes content.
    transport.online = False
    shadow_db.update_task("p1", 10, TaskPatch(description="Shadow description"))
    main_db.update_task("p1", 10, TaskPatch(content="Main renamed title"))

    # Reconnect -> 409 happens, 3-way field merge resolves automatically!
    transport.online = True
    snap = engine.sync_once()
    assert snap.status == SyncStatus.SYNCED
    assert snap.conflict_count == 0
    assert snap.pending_count == 0

    final_main = main_db.get_project("p1").columns[0].tasks[0]
    final_shadow = shadow_db.get_project("p1").columns[0].tasks[0]
    assert final_main.content == "Main renamed title"
    assert final_main.description == "Shadow description"
    assert final_shadow.content == "Main renamed title"
    assert final_shadow.description == "Shadow description"


def test_same_field_conflict_and_manual_resolution(main_and_shadow):
    main_db: ProjectsDatabase = main_and_shadow["main_db"]
    shadow_db: ProjectsDatabase = main_and_shadow["shadow_db"]
    engine: SyncEngine = main_and_shadow["shadow_engine"]
    transport: _SwitchableMainTransport = main_and_shadow["transport"]

    main_db.create_project(ProjectCreate(id="p1", name="ConflictProj"))
    main_db.create_task("p1", "todo", TaskCreate(id=20, content="Task B", description="Original"))
    main_db.create_project(ProjectCreate(id="p2", name="OtherProj"))
    assert engine.sync_once().status == SyncStatus.SYNCED

    # Offline: Shadow edits description of task 20 AND creates a task in unrelated p2.
    transport.online = False
    shadow_db.update_task("p1", 20, TaskPatch(description="Shadow version"))
    shadow_db.create_task("p2", "todo", TaskCreate(id=21, content="Unrelated task"))

    # Main also edits description of task 20.
    main_db.update_task("p1", 20, TaskPatch(description="Main version"))

    # Reconnect -> conflict recorded for task 20, while p2 still syncs cleanly!
    transport.online = True
    snap = engine.sync_once()
    assert snap.status == SyncStatus.CONFLICT
    assert snap.conflict_count == 1
    assert any(t.id == 21 for t in main_db.get_project("p2").columns[0].tasks)

    conflicts = engine.store.list_conflicts()
    assert len(conflicts) == 1
    cf = conflicts[0]
    assert cf.conflicting_fields == ["description"]
    assert cf.local_fields == {"description": "Shadow version"}
    assert cf.server_fields == {"description": "Main version"}

    # Resolve choosing keep_local -> Shadow version wins on both Main and Shadow.
    resolved_snap = engine.resolve_conflict(cf.conflict_id, "keep_local")
    assert resolved_snap.status == SyncStatus.SYNCED
    assert resolved_snap.conflict_count == 0
    assert main_db.get_project("p1").columns[0].tasks[0].description == "Shadow version"
    assert shadow_db.get_project("p1").columns[0].tasks[0].description == "Shadow version"


def test_keep_server_resolution_discards_local_conflict(main_and_shadow):
    main_db: ProjectsDatabase = main_and_shadow["main_db"]
    shadow_db: ProjectsDatabase = main_and_shadow["shadow_db"]
    engine: SyncEngine = main_and_shadow["shadow_engine"]
    transport: _SwitchableMainTransport = main_and_shadow["transport"]

    main_db.create_project(ProjectCreate(id="p1", name="Proj"))
    main_db.create_task("p1", "todo", TaskCreate(id=30, content="Task C", description="Base"))
    assert engine.sync_once().status == SyncStatus.SYNCED

    transport.online = False
    shadow_db.update_task("p1", 30, TaskPatch(description="Shadow edit"))
    main_db.update_task("p1", 30, TaskPatch(description="Main edit"))

    transport.online = True
    assert engine.sync_once().status == SyncStatus.CONFLICT
    cf = engine.store.list_conflicts()[0]

    snap = engine.resolve_conflict(cf.conflict_id, "keep_server")
    assert snap.status == SyncStatus.SYNCED
    assert snap.conflict_count == 0
    assert main_db.get_project("p1").columns[0].tasks[0].description == "Main edit"
    assert shadow_db.get_project("p1").columns[0].tasks[0].description == "Main edit"
