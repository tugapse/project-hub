from datetime import datetime, timedelta, timezone

from server import main
from server.entities.dto import Project
from server.services.history import HistoryAuthor, HistoryStore


def test_history_records_author_session_and_api_token(logged_in, client):
    # Create project via browser session
    p = logged_in.post("/api/projects", json={"name": "Alpha"}).json()

    # Issue an API token named "Jarvis" and create a task with it
    user = main.auth_store.list_users()[0]
    raw_token, _ = main.auth_store.issue_token(user.id, "api", "Jarvis")
    headers = {"Authorization": f"Bearer {raw_token}"}

    t = client.post(
        f"/api/projects/{p['id']}/columns/todo/tasks",
        json={"content": "Deploy"},
        headers=headers,
    ).json()
    client.post(
        f"/api/projects/{p['id']}/tasks/{t['id']}/move",
        json={"column": "done", "before": None},
        headers=headers,
    )

    hist = logged_in.get("/api/history").json()
    ops = hist["operations"]
    assert len(ops) == 3

    # Newest first
    assert ops[0]["operation"] == "task.move"
    assert ops[0]["author"]["kind"] == "api"
    assert ops[0]["author"]["label"] == "Jarvis"
    assert "Deploy" in ops[0]["summary"]
    assert "Done" in ops[0]["summary"]

    assert ops[2]["operation"] == "project.create"
    assert ops[2]["author"]["kind"] == "session"
    assert "admin (web)" == ops[2]["author"]["label"]

    # Daily snapshot created automatically
    assert len(hist["snapshots"]) == 1
    assert hist["snapshots"][0]["project_count"] == 1


def test_undo_task_move_update_and_delete(logged_in):
    p = logged_in.post("/api/projects", json={"name": "Board"}).json()
    pid = p["id"]
    t = logged_in.post(f"/api/projects/{pid}/columns/todo/tasks", json={"content": "Original"}).json()
    tid = t["id"]

    # Move to done (activates project + sets completedAt)
    logged_in.post(f"/api/projects/{pid}/tasks/{tid}/move", json={"column": "done", "before": None})
    assert logged_in.get(f"/api/projects/{pid}").json()["status"] == "active"

    # Undo the move -> back in todo, completedAt cleared, project back to not_started
    move_op = logged_in.get("/api/history").json()["operations"][0]
    r = logged_in.post(f"/api/history/operations/{move_op['id']}/undo")
    assert r.status_code == 200
    body = r.json()
    assert body["entry"]["operation"] == "history.undo"
    proj = logged_in.get(f"/api/projects/{pid}").json()
    assert proj["status"] == "not_started"
    assert [x["id"] for x in proj["columns"][0]["tasks"]] == [tid]
    assert proj["columns"][0]["tasks"][0]["completedAt"] is None

    # Update task, then undo update
    logged_in.patch(f"/api/projects/{pid}/tasks/{tid}", json={"content": "Renamed", "notes": "Extra"})
    upd_op = logged_in.get("/api/history").json()["operations"][0]
    assert logged_in.post(f"/api/history/operations/{upd_op['id']}/undo").status_code == 200
    task = logged_in.get(f"/api/projects/{pid}").json()["columns"][0]["tasks"][0]
    assert task["content"] == "Original"
    assert task["notes"] == ""

    # Delete task, then undo delete -> task comes back!
    logged_in.delete(f"/api/projects/{pid}/tasks/{tid}")
    assert logged_in.get(f"/api/projects/{pid}").json()["columns"][0]["tasks"] == []
    del_op = logged_in.get("/api/history").json()["operations"][0]
    assert logged_in.post(f"/api/history/operations/{del_op['id']}/undo").status_code == 200
    assert [x["id"] for x in logged_in.get(f"/api/projects/{pid}").json()["columns"][0]["tasks"]] == [tid]


def test_restore_snapshot_is_recorded_and_undoable(logged_in):
    p1 = logged_in.post("/api/projects", json={"name": "Keep Me"}).json()
    snap_id = logged_in.get("/api/history").json()["snapshots"][0]["id"]

    # Now mutate: delete p1 and add p2
    logged_in.delete(f"/api/projects/{p1['id']}")
    logged_in.post("/api/projects", json={"name": "After Snapshot"})
    assert [p["name"] for p in logged_in.get("/api/projects").json()] == ["After Snapshot"]

    # Restore snapshot -> back to "Keep Me"
    r = logged_in.post(f"/api/history/snapshots/{snap_id}/restore")
    assert r.status_code == 200
    entry = r.json()["entry"]
    assert entry["operation"] == "history.restore"
    assert [p["name"] for p in logged_in.get("/api/projects").json()] == ["Keep Me"]

    # And the restore itself is in history and can be undone!
    ops = logged_in.get("/api/history").json()["operations"]
    assert ops[0]["id"] == entry["id"]
    assert logged_in.post(f"/api/history/operations/{entry['id']}/undo").status_code == 200
    assert [p["name"] for p in logged_in.get("/api/projects").json()] == ["After Snapshot"]


def test_retention_policy_prunes_old_ops_and_snapshots(tmp_path):
    store = HistoryStore(tmp_path / "history", op_retention_days=7, snapshot_retention_days=14)
    author = HistoryAuthor(username="admin", kind="session", label="admin (web)")
    now = datetime(2026, 6, 30, 12, 0, tzinfo=timezone.utc)
    old_op_time = now - timedelta(days=20)
    recent_op_time = now - timedelta(days=2)

    proj = Project(id="p1", name="P1", columns=[])
    store.record(
        author=author,
        operation="project.create",
        summary="Old",
        previous_state={"project_id": "p1"},
        current_projects=[proj],
        now=old_op_time,
    )
    store.record(
        author=author,
        operation="project.update",
        summary="Recent",
        previous_state={"project_id": "p1", "fields": {}},
        current_projects=[proj],
        now=recent_op_time,
    )

    store.prune(now=now)
    ops = store.list_operations()
    assert len(ops) == 1
    assert ops[0].summary == "Recent"

    snaps = store.list_snapshots()
    assert len(snaps) == 1
    assert snaps[0].date == recent_op_time.strftime("%Y-%m-%d")


def test_history_isolates_users(logged_in, other_user):
    logged_in.post("/api/projects", json={"name": "Private"})
    assert len(logged_in.get("/api/history").json()["operations"]) == 1
    assert other_user.get("/api/history").json()["operations"] == []
