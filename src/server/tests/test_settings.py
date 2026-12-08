

def test_settings_require_auth(client):
    assert client.get("/api/settings").status_code == 401
    assert client.put("/api/settings", json={}).status_code == 401


def test_settings_defaults(logged_in):
    r = logged_in.get("/api/settings")
    assert r.status_code == 200
    assert r.json() == {"archiveDoneAfterDays": 14, "theme": "light"}


def test_settings_roundtrip_and_persist(logged_in, data_dir):
    r = logged_in.put("/api/settings", json={"archiveDoneAfterDays": 3, "theme": "dark"})
    assert r.status_code == 200
    assert logged_in.get("/api/settings").json() == {"archiveDoneAfterDays": 3, "theme": "dark"}
    files = list((data_dir / "users").glob("*/settings.json"))
    assert len(files) == 1


def test_settings_validation(logged_in):
    assert logged_in.put("/api/settings", json={"archiveDoneAfterDays": -1}).status_code == 422
    assert logged_in.put("/api/settings", json={"theme": "pink"}).status_code == 422


def test_settings_are_per_user(logged_in, other_user):
    logged_in.put("/api/settings", json={"archiveDoneAfterDays": 1, "theme": "dark"})
    assert other_user.get("/api/settings").json()["archiveDoneAfterDays"] == 14


def test_projects_keep_completed_at_and_archived_tasks(logged_in):
    task = {"id": 1, "content": "Old", "completedAt": "2026-01-01T00:00:00.000Z"}
    project = {
        "id": "p1",
        "name": "P",
        "columns": [{"id": "done", "title": "Done", "tasks": []}],
        "archivedTasks": [task],
    }
    assert logged_in.post("/api/projects", json=[project]).status_code == 200
    stored = logged_in.get("/api/projects").json()[0]
    assert stored["archivedTasks"][0]["completedAt"] == "2026-01-01T00:00:00.000Z"
