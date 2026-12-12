def test_revisions_returned_and_incremented(logged_in):
    r = logged_in.post("/api/projects", json={"name": "RevProj"})
    assert r.status_code == 201
    assert r.headers["ETag"] == '"1"'
    p = r.json()
    assert p["revision"] == 1

    # GET returns revision + ETag
    r = logged_in.get(f"/api/projects/{p['id']}")
    assert r.headers["ETag"] == '"1"'
    assert r.json()["revision"] == 1

    # PATCH project increments revision
    r = logged_in.patch(
        f"/api/projects/{p['id']}",
        json={"name": "RevProj 2"},
        headers={"If-Match": '"1"'},
    )
    assert r.status_code == 200
    assert r.json()["revision"] == 2
    assert r.headers["ETag"] == '"2"'

    # Create task starts at revision 1
    r = logged_in.post(f"/api/projects/{p['id']}/columns/todo/tasks", json={"content": "T1"})
    assert r.status_code == 201
    assert r.headers["ETag"] == '"1"'
    t = r.json()
    assert t["revision"] == 1


def test_two_clients_editing_same_task_returns_409_with_current(logged_in):
    p = logged_in.post("/api/projects", json={"name": "Collab"}).json()
    pid = p["id"]
    t = logged_in.post(f"/api/projects/{pid}/columns/todo/tasks", json={"content": "Draft"}).json()
    tid = t["id"]
    assert t["revision"] == 1

    # Client A edits task with If-Match: "1" -> succeeds, revision becomes 2
    r_a = logged_in.patch(
        f"/api/projects/{pid}/tasks/{tid}",
        json={"content": "Client A edit"},
        headers={"If-Match": '"1"'},
    )
    assert r_a.status_code == 200
    assert r_a.json()["revision"] == 2

    # Client B (stale revision 1) tries to edit the same task -> 409 with current value
    r_b = logged_in.patch(
        f"/api/projects/{pid}/tasks/{tid}",
        json={"content": "Client B edit"},
        headers={"If-Match": '"1"'},
    )
    assert r_b.status_code == 409
    body = r_b.json()
    assert body["code"] == "revision_conflict"
    assert body["expected"] == 1
    assert body["actual"] == 2
    assert body["current"]["content"] == "Client A edit"
    assert body["current"]["revision"] == 2

    # Client B tries to move or delete with stale revision 1 -> also 409
    r_move = logged_in.post(
        f"/api/projects/{pid}/tasks/{tid}/move",
        json={"column": "done", "before": None},
        headers={"If-Match": "1"},
    )
    assert r_move.status_code == 409
    assert r_move.json()["current"]["content"] == "Client A edit"

    r_del = logged_in.delete(
        f"/api/projects/{pid}/tasks/{tid}",
        headers={"If-Match": '"1"'},
    )
    assert r_del.status_code == 409

    # Retrying with current revision "2" succeeds
    r_b_retry = logged_in.patch(
        f"/api/projects/{pid}/tasks/{tid}",
        json={"content": "Client B merged"},
        headers={"If-Match": '"2"'},
    )
    assert r_b_retry.status_code == 200
    assert r_b_retry.json()["revision"] == 3


def test_two_clients_editing_different_tasks_do_not_conflict(logged_in):
    p = logged_in.post("/api/projects", json={"name": "Parallel"}).json()
    pid = p["id"]
    t1 = logged_in.post(f"/api/projects/{pid}/columns/todo/tasks", json={"content": "Task 1"}).json()
    t2 = logged_in.post(f"/api/projects/{pid}/columns/todo/tasks", json={"content": "Task 2"}).json()

    r1 = logged_in.patch(
        f"/api/projects/{pid}/tasks/{t1['id']}",
        json={"content": "Task 1 updated"},
        headers={"If-Match": '"1"'},
    )
    r2 = logged_in.patch(
        f"/api/projects/{pid}/tasks/{t2['id']}",
        json={"content": "Task 2 updated"},
        headers={"If-Match": '"1"'},
    )
    assert r1.status_code == 200
    assert r2.status_code == 200


def test_project_conflict_on_stale_if_match(logged_in):
    p = logged_in.post("/api/projects", json={"name": "Proj"}).json()
    pid = p["id"]

    assert logged_in.patch(f"/api/projects/{pid}", json={"name": "Proj A"}, headers={"If-Match": '"1"'}).status_code == 200

    r = logged_in.patch(f"/api/projects/{pid}", json={"name": "Proj B"}, headers={"If-Match": '"1"'})
    assert r.status_code == 409
    assert r.json()["current"]["name"] == "Proj A"
    assert r.json()["actual"] == 2

    # Delete with stale revision also 409
    r_del = logged_in.delete(f"/api/projects/{pid}", headers={"If-Match": '"1"'})
    assert r_del.status_code == 409
