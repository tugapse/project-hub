from datetime import datetime, timedelta, timezone


def _create_project(client, name="Alpha", **extra):
    r = client.post("/api/projects", json={"name": name, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def _create_task(client, pid, cid="todo", content="Task 1", **extra):
    r = client.post(f"/api/projects/{pid}/columns/{cid}/tasks", json={"content": content, **extra})
    assert r.status_code == 201, r.text
    return r.json(), r.headers


def test_project_crud_and_move(logged_in):
    p1 = _create_project(logged_in, "Alpha")
    p2 = _create_project(logged_in, "Beta")
    p3 = _create_project(logged_in, "Gamma")

    assert p1["status"] == "not_started"
    assert [c["id"] for c in p1["columns"]] == ["todo", "doing", "done"]

    # GET single project
    r = logged_in.get(f"/api/projects/{p1['id']}")
    assert r.status_code == 200
    assert r.json()["name"] == "Alpha"

    # PATCH only updates sent fields
    r = logged_in.patch(f"/api/projects/{p1['id']}", json={"name": "Alpha Renamed"})
    assert r.status_code == 200
    assert r.json()["name"] == "Alpha Renamed"
    assert r.json()["status"] == "not_started"

    # Move Gamma before Alpha and mark it active
    r = logged_in.post(f"/api/projects/{p3['id']}/move", json={"before": p1["id"], "status": "active"})
    assert r.status_code == 200
    assert r.json()["status"] == "active"

    order = [p["id"] for p in logged_in.get("/api/projects").json()]
    assert order == [p3["id"], p1["id"], p2["id"]]

    # Move with deleted/missing `before` goes to the end
    r = logged_in.post(f"/api/projects/{p3['id']}/move", json={"before": "nonexistent"})
    assert r.status_code == 200
    order = [p["id"] for p in logged_in.get("/api/projects").json()]
    assert order == [p1["id"], p2["id"], p3["id"]]

    # Delete
    r = logged_in.delete(f"/api/projects/{p2['id']}")
    assert r.status_code == 204
    assert logged_in.get(f"/api/projects/{p2['id']}").status_code == 404


def test_column_crud_and_move(logged_in):
    p = _create_project(logged_in, "Board")
    pid = p["id"]

    r = logged_in.post(f"/api/projects/{pid}/columns", json={"title": "Review"})
    assert r.status_code == 201
    col = r.json()
    assert col["id"] == "review"

    r = logged_in.patch(f"/api/projects/{pid}/columns/{col['id']}", json={"title": "In Review"})
    assert r.status_code == 200
    assert r.json()["title"] == "In Review"

    # Move review before done
    r = logged_in.post(f"/api/projects/{pid}/columns/{col['id']}/move", json={"before": "done"})
    assert r.status_code == 200
    col_ids = [c["id"] for c in logged_in.get(f"/api/projects/{pid}").json()["columns"]]
    assert col_ids == ["todo", "doing", "review", "done"]

    # Delete column
    r = logged_in.delete(f"/api/projects/{pid}/columns/{col['id']}")
    assert r.status_code == 204
    col_ids = [c["id"] for c in logged_in.get(f"/api/projects/{pid}").json()["columns"]]
    assert col_ids == ["todo", "doing", "done"]


def test_task_crud_partial_patch_and_delete(logged_in):
    p = _create_project(logged_in, "Tasks")
    pid = p["id"]

    t, _ = _create_task(logged_in, pid, "todo", "Initial", description="desc", notes="n1", color="#111111")
    tid = t["id"]

    # Partial PATCH: only change content, keep description/notes/color intact
    r = logged_in.patch(f"/api/projects/{pid}/tasks/{tid}", json={"content": "Updated"})
    assert r.status_code == 200
    updated = r.json()
    assert updated["content"] == "Updated"
    assert updated["description"] == "desc"
    assert updated["notes"] == "n1"
    assert updated["color"] == "#111111"

    # Checklist update
    r = logged_in.patch(
        f"/api/projects/{pid}/tasks/{tid}",
        json={"checklist": [{"text": "step 1", "completed": True}]},
    )
    assert r.status_code == 200
    assert r.json()["checklist"] == [{"text": "step 1", "completed": True}]

    # Delete task
    r = logged_in.delete(f"/api/projects/{pid}/tasks/{tid}")
    assert r.status_code == 204
    assert logged_in.delete(f"/api/projects/{pid}/tasks/{tid}").status_code == 404


def test_task_move_reorder_and_missing_before_fallback(logged_in):
    p = _create_project(logged_in, "Reorder")
    pid = p["id"]

    t1, _ = _create_task(logged_in, pid, "todo", "T1")
    t2, _ = _create_task(logged_in, pid, "todo", "T2")
    t3, _ = _create_task(logged_in, pid, "todo", "T3")

    # Move T3 before T1 in same column -> [T3, T1, T2]
    r = logged_in.post(f"/api/projects/{pid}/tasks/{t3['id']}/move", json={"column": "todo", "before": t1["id"]})
    assert r.status_code == 200
    todo_ids = [t["id"] for t in logged_in.get(f"/api/projects/{pid}").json()["columns"][0]["tasks"]]
    assert todo_ids == [t3["id"], t1["id"], t2["id"]]

    # Delete T2, then try to move T3 before the now-deleted T2 -> falls back to end of column
    assert logged_in.delete(f"/api/projects/{pid}/tasks/{t2['id']}").status_code == 204
    r = logged_in.post(f"/api/projects/{pid}/tasks/{t3['id']}/move", json={"column": "todo", "before": t2["id"]})
    assert r.status_code == 200
    todo_ids = [t["id"] for t in logged_in.get(f"/api/projects/{pid}").json()["columns"][0]["tasks"]]
    assert todo_ids == [t1["id"], t3["id"]]

    # Move T1 to doing with missing `before` -> appends to end of doing
    t4, _ = _create_task(logged_in, pid, "doing", "T4")
    r = logged_in.post(f"/api/projects/{pid}/tasks/{t1['id']}/move", json={"column": "doing", "before": 999999})
    assert r.status_code == 200
    doing_ids = [t["id"] for t in logged_in.get(f"/api/projects/{pid}").json()["columns"][1]["tasks"]]
    assert doing_ids == [t4["id"], t1["id"]]


def test_server_business_rules_completed_at_and_auto_activate(logged_in):
    p = _create_project(logged_in, "Rules")
    pid = p["id"]

    # Adding to first column keeps project not_started and completedAt is None
    t1, headers = _create_task(logged_in, pid, "todo", "First")
    assert t1["completedAt"] is None
    assert headers["X-Project-Status"] == "not_started"
    assert logged_in.get(f"/api/projects/{pid}").json()["status"] == "not_started"

    # Moving to doing activates the project; completedAt stays None
    r = logged_in.post(f"/api/projects/{pid}/tasks/{t1['id']}/move", json={"column": "doing", "before": None})
    assert r.status_code == 200
    assert r.json()["completedAt"] is None
    assert r.headers["X-Project-Status"] == "active"
    assert logged_in.get(f"/api/projects/{pid}").json()["status"] == "active"

    # Moving to done stamps completedAt
    r = logged_in.post(f"/api/projects/{pid}/tasks/{t1['id']}/move", json={"column": "done", "before": None})
    assert r.status_code == 200
    stamped = r.json()["completedAt"]
    assert stamped is not None

    # Moving out of done clears completedAt
    r = logged_in.post(f"/api/projects/{pid}/tasks/{t1['id']}/move", json={"column": "todo", "before": None})
    assert r.status_code == 200
    assert r.json()["completedAt"] is None

    # Archived projects do not auto-activate when a task is added to doing
    p_arch = _create_project(logged_in, "Archived", status="archived")
    _, headers = _create_task(logged_in, p_arch["id"], "doing", "Stay archived")
    assert headers["X-Project-Status"] == "archived"
    assert logged_in.get(f"/api/projects/{p_arch['id']}").json()["status"] == "archived"


def test_archive_and_restore_tasks(logged_in):
    p = _create_project(logged_in, "ArchiveTest")
    pid = p["id"]

    old_iso = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat().replace("+00:00", "Z")
    t_old, _ = _create_task(logged_in, pid, "done", "Old done", completedAt=old_iso)
    t_new, _ = _create_task(logged_in, pid, "done", "Recent done")

    # Archive stale (> 14 days)
    r = logged_in.post(f"/api/projects/{pid}/tasks/archive", json={"older_than_days": 14})
    assert r.status_code == 200
    proj = r.json()
    assert [t["id"] for t in proj["archivedTasks"]] == [t_old["id"]]
    assert [t["id"] for t in proj["columns"][2]["tasks"]] == [t_new["id"]]

    # Restore archived task back to head of done
    r = logged_in.post(f"/api/projects/{pid}/tasks/{t_old['id']}/restore")
    assert r.status_code == 200
    assert r.json()["completedAt"] != old_iso
    proj = logged_in.get(f"/api/projects/{pid}").json()
    assert proj["archivedTasks"] == []
    assert [t["id"] for t in proj["columns"][2]["tasks"]] == [t_old["id"], t_new["id"]]

    # Manual archive by task_ids
    r = logged_in.post(f"/api/projects/{pid}/tasks/archive", json={"task_ids": [t_new["id"]]})
    assert r.status_code == 200
    assert [t["id"] for t in r.json()["archivedTasks"]] == [t_new["id"]]

    # Can delete an archived task directly via DELETE /tasks/{tid}
    assert logged_in.delete(f"/api/projects/{pid}/tasks/{t_new['id']}").status_code == 204
    assert logged_in.get(f"/api/projects/{pid}").json()["archivedTasks"] == []


def test_bulk_post_is_deprecated_but_still_works(logged_in):
    payload = [
        {
            "id": "bulk-1",
            "name": "Bulk Project",
            "status": "active",
            "columns": [{"id": "todo", "title": "To Do", "tasks": []}],
            "archivedTasks": [],
        }
    ]
    r = logged_in.post("/api/projects", json=payload)
    assert r.status_code == 200
    assert r.headers.get("Deprecation") == "true"
    assert r.json() == {"status": "success", "count": 1}


def test_granular_endpoints_isolate_users(logged_in, other_user):
    p = _create_project(logged_in, "Secret")
    assert other_user.get(f"/api/projects/{p['id']}").status_code == 404
    assert other_user.patch(f"/api/projects/{p['id']}", json={"name": "Hacked"}).status_code == 404
    assert other_user.delete(f"/api/projects/{p['id']}").status_code == 404
