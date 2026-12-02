import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from src.server.entities.dto import (
    ChecklistItem,
    Column,
    Project,
    ProjectStatus,
    Task,
)
from src.server.main import app, database
from src.server.services.database import DatabaseError, ProjectsDatabase


class TestDTOModels(unittest.TestCase):
    """Unit tests for Pydantic data models."""

    def test_checklist_item_creation(self):
        item = ChecklistItem(text="Task line", completed=True)
        self.assertEqual(item.text, "Task line")
        self.assertTrue(item.completed)

    def test_task_defaults(self):
        task = Task(id=1, content="Test Task")
        self.assertEqual(task.id, 1)
        self.assertEqual(task.content, "Test Task")
        self.assertEqual(task.description, "")
        self.assertEqual(task.color, "#ccc")
        self.assertEqual(task.icon, "📄")
        self.assertEqual(task.checklistTitle, "")
        self.assertEqual(task.checklist, [])
        self.assertEqual(task.notes, "")

    def test_column_creation(self):
        task = Task(id=1, content="Task 1")
        column = Column(id="col-1", title="To Do", tasks=[task])
        self.assertEqual(column.id, "col-1")
        self.assertEqual(column.title, "To Do")
        self.assertEqual(len(column.tasks), 1)

    def test_project_defaults_and_status(self):
        project = Project(id="proj-1", name="Project 1", columns=[])
        self.assertEqual(project.id, "proj-1")
        self.assertEqual(project.status, ProjectStatus.ACTIVE)

        archived_project = Project(
            id="proj-2",
            name="Project 2",
            columns=[],
            status=ProjectStatus.ARCHIVED,
        )
        self.assertEqual(archived_project.status, ProjectStatus.ARCHIVED)


class TestProjectsDatabase(unittest.TestCase):
    """Unit tests for ProjectsDatabase service."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db = ProjectsDatabase(directory=Path(self.tmp_dir.name))

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_initial_state(self):
        self.assertEqual(self.db.get_projects(), [])
    def test_sanitize_projects(self):
        p_active = Project(id="1", name="Active", columns=[], status=ProjectStatus.ACTIVE)
        p_not_started = Project(id="2", name="Not Started", columns=[], status=ProjectStatus.NOT_STARTED)
        p_archived = Project(id="3", name="Archived", columns=[], status=ProjectStatus.ARCHIVED)

        sanitized = self.db.sanitize_projects([p_active, p_not_started, p_archived])
        self.assertEqual(len(sanitized["active"]), 2)
        self.assertEqual(len(sanitized["archived"]), 1)
        self.assertIn(p_active, sanitized["active"])
        self.assertIn(p_not_started, sanitized["active"])
        self.assertIn(p_archived, sanitized["archived"])

    def test_get_projects_combines_storage(self):
        p1 = Project(id="1", name="P1", columns=[], status=ProjectStatus.ACTIVE)
        p2 = Project(id="2", name="P2", columns=[], status=ProjectStatus.ARCHIVED)

        self.db._projects_storage = [p1]
        self.db._archived_projects_storage = [p2]

        projects = self.db.get_projects()
        self.assertEqual(len(projects), 2)
        self.assertIn(p1, projects)
        self.assertIn(p2, projects)

    def test_load_json_file_non_existent(self):
        non_existent = Path("/non/existent/path/projects.json")
        result = self.db.load_json_file(non_existent)
        self.assertEqual(result, [])

    def test_load_json_file_valid(self):
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".json") as f:
            json.dump([{"id": "p1", "name": "Test", "columns": [], "status": "active"}], f)
            temp_path = Path(f.name)

        try:
            result = self.db.load_json_file(temp_path)
            self.assertEqual(len(result), 1)
            self.assertEqual(result[0].id, "p1")
        finally:
            if temp_path.exists():
                temp_path.unlink()

    def test_load_json_file_invalid_json(self):
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".json") as f:
            f.write("invalid json content")
            temp_path = Path(f.name)

        try:
            result = self.db.load_json_file(temp_path)
            self.assertEqual(result, [])
        finally:
            if temp_path.exists():
                temp_path.unlink()

    def test_save_to_disk_success(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            db = ProjectsDatabase(tmp_path)
            db_file = tmp_path / "projects.json"
            archived_db_file = tmp_path / "projects_archived.json"

            p_active = Project(id="1", name="Active", columns=[], status=ProjectStatus.ACTIVE)
            p_archived = Project(id="2", name="Archived", columns=[], status=ProjectStatus.ARCHIVED)

            db.save_to_disk([p_active, p_archived])

            self.assertTrue(db_file.exists())
            self.assertTrue(archived_db_file.exists())
            self.assertEqual(len(db.get_projects()), 2)

    def test_save_to_disk_oserror_raises_database_error(self):
        with patch.object(self.db, "_write_json_atomic", side_effect=OSError("Disk write error")):
            with self.assertRaises(DatabaseError):
                self.db.save_to_disk([])


from src.server.security import require_auth, Principal
from unittest.mock import MagicMock

class TestAPIEndpoints(unittest.TestCase):
    """Integration tests for FastAPI endpoints."""

    def setUp(self):
        self.client = TestClient(app)
        # Bypass authentication
        user = MagicMock()
        user.username = "test_user"
        principal = Principal(user=user, token=MagicMock())
        app.dependency_overrides[require_auth] = lambda: principal

    def tearDown(self):
        app.dependency_overrides.clear()
    def test_get_projects_endpoint(self):
        mock_db = MagicMock()
        mock_db.get_projects.return_value = [
            Project(id="p1", name="Test Project", columns=[], status=ProjectStatus.ACTIVE)
        ]
        from src.server.main import user_database
        app.dependency_overrides[user_database] = lambda: mock_db
        try:
            response = self.client.get("/api/projects")
            self.assertEqual(response.status_code, 200)
            data = response.json()
            self.assertEqual(len(data), 1)
        finally:
            app.dependency_overrides.clear()
        self.assertEqual(data[0]["id"], "p1")
        self.assertEqual(data[0]["name"], "Test Project")

    @patch("src.server.main.database.save_to_disk")
    @patch("src.server.main.database.get_projects")
    def test_update_projects_endpoint_success(self, mock_get_projects, mock_save_to_disk):
        mock_get_projects.return_value = [
            Project(id="p1", name="Project 1", columns=[], status=ProjectStatus.ACTIVE)
        ]
        payload = [{"id": "p1", "name": "Project 1", "columns": [], "status": "active"}]
        response = self.client.post("/api/projects", json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "success", "count": 1})
        mock_save_to_disk.assert_called_once()

    @patch("src.server.main.database.save_to_disk")
    @patch("src.server.main.database.get_projects")
    def test_update_projects_fetches_before_saving(self, mock_get_projects, mock_save_to_disk):
        call_sequence = []
        mock_get_projects.side_effect = lambda: call_sequence.append("get_projects") or []
        mock_save_to_disk.side_effect = lambda projects: call_sequence.append("save_to_disk")

        payload = [{"id": "p1", "name": "Project 1", "columns": [], "status": "active"}]
        response = self.client.post("/api/projects", json=payload)

        self.assertEqual(response.status_code, 200)
        self.assertIn("get_projects", call_sequence)
        self.assertIn("save_to_disk", call_sequence)
        first_get_idx = call_sequence.index("get_projects")
        save_idx = call_sequence.index("save_to_disk")
        self.assertLess(first_get_idx, save_idx, "get_projects should be called before save_to_disk")

    @patch("src.server.main.database.save_to_disk", side_effect=DatabaseError("Failed to save"))
    def test_update_projects_endpoint_error_handling(self, mock_save_to_disk):
        payload = [{"id": "p1", "name": "Project 1", "columns": [], "status": "active"}]
        response = self.client.post("/api/projects", json=payload)
        self.assertEqual(response.status_code, 500)
        self.assertIn("Failed to save", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()