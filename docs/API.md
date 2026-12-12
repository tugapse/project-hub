# Project Hub API — integration guide

This document specifies the HTTP API of Project Hub, a small Kanban app (projects → columns → tasks). It is written for anyone building a client or an agent tool that reads and changes a user's boards.

- A machine-readable OpenAPI 3 schema is served live at `<BASE_URL>openapi.json`, and an interactive explorer at `<BASE_URL>docs`.
- A minimal reference client (Python, stdlib only) is in [`examples/project_hub_client.py`](../examples/project_hub_client.py).

---

## 1. Base URL

All paths below are relative to the **base URL** of the deployment, which always ends with `/`:

| Setup | Base URL |
| --- | --- |
| Local server (`./run.sh`) | `http://localhost:9998/` |
| Deployed behind nginx (`deploy/`) | `http://<host>/hub/` |

A request to `api/projects` goes to `<BASE_URL>api/projects`, for example `http://raspberrypi.local/hub/api/projects`. Make the base URL configurable in your tool, for example with `PROJECT_HUB_URL`.

All bodies are JSON (`Content-Type: application/json`). Timestamps are not exposed.

---

## 2. Authentication

Every endpoint except `GET api/health` and the device-flow endpoints requires authentication. Send:

```
Authorization: Bearer phub_XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX
```

- Tokens start with `phub_`. They are long-lived API tokens and don't expire, but can be revoked on the server.
- A token belongs to one user. Every request acts on that user's data only, and there is no way to reach another user's projects.
- On a missing, invalid or revoked token, the server returns **`401`** with `{"detail": "Not authenticated"}`. The tool should then ask the user to log in again.

### 2.1 Getting a token: device flow

A tool never handles the user's password. It obtains a token with an OAuth-style device flow (RFC 8628), like `gh auth login`:

```
Tool                                  Server                         User (browser)
 |  POST api/auth/device/code  ------->  |                                 |
 |  <------- device_code, user_code,     |                                 |
 |           verification_uri_complete   |                                 |
 |  show URL + user_code to the user  --------------------------------->  |
 |                                       |  <-- opens URL, signs in,       |
 |  POST api/auth/device/token (poll)    |      checks code, approves      |
 |  <------- 400 authorization_pending   |                                 |
 |  ...every `interval` seconds...       |                                 |
 |  <------- 200 {access_token}          |                                 |
```

**Step 1: start.** `POST api/auth/device/code` (no auth).

```json
// request
{ "client_name": "my-agent on laptop" }      // 1–100 chars; shown to the user when approving

// 200 response
{
  "device_code": "Zx8...long-secret...",       // keep it secret; used only for polling
  "user_code": "BCDF-GH23",                    // short code the user compares in the browser
  "verification_uri": "http://host/hub/",
  "verification_uri_complete": "http://host/hub/?user_code=BCDF-GH23",
  "expires_in": 600,                           // seconds until the codes expire
  "interval": 5                                // minimum seconds between polls
}
```

**Step 2: show.** Show the user `verification_uri_complete` and `user_code` (optionally open the browser). The user signs in and approves the request. The token will belong to the user who approves it.

**Step 3: poll.** `POST api/auth/device/token` (no auth) every `interval` seconds.

```json
// request
{ "device_code": "Zx8..." }

// 200 — approved (returned exactly once)
{ "access_token": "phub_...", "token_type": "bearer" }

// 400 — not yet / failed
{ "error": "authorization_pending" }   // keep polling
{ "error": "slow_down" }               // you polled too fast: add 5 s to the interval, keep polling
{ "error": "access_denied" }           // user denied: stop
{ "error": "expired_token" }           // code expired or already redeemed: stop, start over
```

Note the different error shape: device-token errors use `{"error": ...}`, while every other endpoint uses `{"detail": ...}`.

**Step 4: store.** Store the token securely, for example in a file with mode `0600` or the OS keychain. The reference client uses `~/.config/project-hub/token` and accepts an override via `PROJECT_HUB_TOKEN`. Never log it.

To revoke a token, an admin runs `project-hub tokens list` and `project-hub tokens revoke <id>` on the server. There is no logout endpoint for API tokens.

### 2.2 Checking the token

`GET api/auth/me` → `200`

```json
{ "username": "fabio", "token_kind": "api" }
```

Use it to validate a stored token at startup.

---

## 3. Data model

A user owns a list of **projects**. Each project has an ordered list of **columns**, and each column has an ordered list of **tasks**.

### Project

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string | Unique within the user. The web app uses `Date.now().toString()`, e.g. `"1731686400000"`. Any unique string works. |
| `name` | string | |
| `status` | `"not_started"` \| `"active"` \| `"archived"` | Defaults to `"active"` if omitted. |
| `columns` | Column[] | Order is the display order (left → right). |
| `archivedTasks` | Task[] | Done tasks moved off the board (see archive rules below). Defaults to `[]`. Keep it when you write. |
| `revision` | integer | Monotonic revision incremented on project metadata/column changes (starts at `1`). Returned as `ETag` on single-project responses. |

### Column

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string | Unique within the project. |
| `title` | string | Shown as the column header. |
| `tasks` | Task[] | Order is the display order (top → bottom). |

New projects created by the web app always get these three columns:

```json
[
  { "id": "todo",  "title": "To Do", "tasks": [] },
  { "id": "doing", "title": "Doing", "tasks": [] },
  { "id": "done",  "title": "Done",  "tasks": [] }
]
```

Older projects may differ, so always find columns by `id` or `title` at runtime instead of assuming positions. The column with id `done` is shown as completed in the UI, and its tasks are the ones that get archived.

### Task

| Field | Type | Default | Notes |
| --- | --- | --- | --- |
| `id` | **integer** | — | Unique within the project. The web app uses `Date.now()` (ms). Use the same, e.g. `int(time.time() * 1000)`, and make sure it doesn't collide. |
| `content` | string | — | The task title shown on the card. |
| `description` | string | `""` | |
| `notes` | string | `""` | |
| `color` | string | `"#ccc"` | CSS color for the card's left border. UI palette: `#61bd4f` green, `#f2d600` yellow, `#ff9f1a` orange, `#eb5a46` red, `#c377e0` purple, `#0079bf` blue, `#475569` neutral (default for new tasks). |
| `icon` | string | `"📄"` | An emoji. UI choices: 📝 🚀 🧪 🐞 ✅ 🔥 ⚙️ 💬, or `""` for none. |
| `checklistTitle` | string | `""` | Heading of the checklist. The UI uses `"Todos :"`. |
| `completedAt` | string \| null | `null` | ISO 8601 time the task entered the `done` column. Set it when you move a task into `done`; set `null` when you move it out. |
| `checklist` | ChecklistItem[] | `[]` | |
| `revision` | integer | `1` | Monotonic revision incremented on every task edit, move, or restore. Returned as `ETag` on single-task responses. |

### ChecklistItem

| Field | Type |
| --- | --- |
| `text` | string |
| `completed` | boolean |

### Full example

```json
[
  {
    "id": "1731686400000",
    "name": "Website",
    "status": "active",
    "columns": [
      { "id": "todo", "title": "To Do", "tasks": [
        {
          "id": 1731686500000,
          "content": "Write landing page copy",
          "description": "Hero + 3 feature blocks",
          "color": "#0079bf",
          "icon": "📝",
          "checklistTitle": "Todos :",
          "checklist": [
            { "text": "Hero", "completed": true },
            { "text": "Features", "completed": false }
          ],
          "notes": ""
        }
      ]},
      { "id": "doing", "title": "Doing", "tasks": [] },
      { "id": "done",  "title": "Done",  "tasks": [] }
    ]
  }
]
```

### Status & archive rules (applied by the server)

When you use the granular endpoints (§4), the server enforces these rules automatically:

- New projects created via `POST api/projects` default to `status: "not_started"` and the three default columns (`todo`, `doing`, `done`).
- A `not_started` project becomes `active` as soon as any task is created in or moved to a column other than the first one. `archived` projects are never auto-activated.
- When a task is created in or moved into the `done` column, its `completedAt` is stamped with the current UTC ISO 8601 time (if not already set). Moving it out of `done` clears `completedAt` to `null`.
- Done tasks can be archived via `POST api/projects/{pid}/tasks/archive` (by explicit `task_ids` or `older_than_days`) and restored to the top of `done` with a fresh `completedAt` via `POST api/projects/{pid}/tasks/{tid}/restore`.

---

## 4. Endpoints

### `GET api/health`

No auth. Returns `200 {"status": "ok"}`. Use it for connectivity checks.

### Projects

| Method & path | Body | Response | Notes |
| --- | --- | --- | --- |
| `GET api/projects` | — | `200 Project[]` | All projects (active, not started, archived). |
| `GET api/projects/{pid}` | — | `200 Project` | Single project (`404` if missing). |
| `POST api/projects` | `{ "name", "id"?, "status"?, "columns"? }` | `201 Project` | Creates a single project. Default status is `"not_started"` and default columns are `todo`/`doing`/`done`. |
| `PATCH api/projects/{pid}` | `{ "name"?, "status"? }` | `200 Project` | Updates only the provided fields. |
| `DELETE api/projects/{pid}` | — | `204` | Deletes the project. |
| `POST api/projects/{pid}/move` | `{ "before": pid \| null, "status"? }` | `200 Project` | Reorders the project immediately before `before` (or at the end if `null` or not found). Optionally updates `status`. |

### Columns

| Method & path | Body | Response | Notes |
| --- | --- | --- | --- |
| `POST api/projects/{pid}/columns` | `{ "title", "id"? }` | `201 Column` | Appends a column to the project. |
| `PATCH api/projects/{pid}/columns/{cid}` | `{ "title"? }` | `200 Column` | Renames the column. |
| `DELETE api/projects/{pid}/columns/{cid}` | — | `204` | Deletes the column and its tasks. |
| `POST api/projects/{pid}/columns/{cid}/move` | `{ "before": cid \| null }` | `200 Column` | Reorders the column before `before` (or at the end if `null` or not found). |

### Tasks

| Method & path | Body | Response | Notes |
| --- | --- | --- | --- |
| `POST api/projects/{pid}/columns/{cid}/tasks` | `{ "content", "id"?, "description"?, "color"?, "icon"?, "checklistTitle"?, "checklist"?, "notes"?, "completedAt"? }` | `201 Task` | Creates a task in column `cid`. Applies `completedAt` and `not_started -> active` rules. Sets `X-Project-Status` header. |
| `PATCH api/projects/{pid}/tasks/{tid}` | Any subset of task fields | `200 Task` | Partial update: only provided fields change. Works for both board and archived tasks. |
| `DELETE api/projects/{pid}/tasks/{tid}` | — | `204` | Deletes the task from the board or archive. |
| `POST api/projects/{pid}/tasks/{tid}/move` | `{ "column": cid, "before": tid \| null }` | `200 Task` | Moves/reorders the task into `column` before `before`. If `before` is `null` or no longer exists in `column`, appends to the end. Applies `completedAt` and `not_started -> active` rules. Sets `X-Project-Status` header. |
| `POST api/projects/{pid}/tasks/archive` | `{ "task_ids"?: int[], "older_than_days"?: int }` | `200 Project` | Moves matching tasks from `done` into `archivedTasks`. |
| `POST api/projects/{pid}/tasks/{tid}/restore` | `{}` | `200 Task` | Restores an archived task to the top of `done` with a fresh `completedAt`. |

### `POST api/projects` (array body — **Deprecated**)

Passing a JSON **array** (`Project[]`) to `POST api/projects` replaces the user's entire project list. This mode is **deprecated** (the response includes `Deprecation: true`), kept only for import/restore and legacy clients, and will be removed in a future release. Use the granular endpoints above for all normal edits.

### Optimistic concurrency (`If-Match` & `409`)

Every project and task carries a monotonic integer `revision` (also returned as `ETag: "<revision>"` on single-resource responses).

To avoid overwriting a concurrent edit on the same project or task, send `If-Match: "<revision>"` on `PATCH`, `move`, or `DELETE` requests:

- If the server's current revision matches, the update succeeds and increments `revision`.
- If another client changed that element in the meantime, the server rejects the write with **`409 Conflict`** and includes the current server state so the client can reconcile or prompt the user:

```json
{
  "detail": "Revision conflict: expected 1, current is 2",
  "code": "revision_conflict",
  "expected": 1,
  "actual": 2,
  "current": { "...current task or project..." }
}
```

Omitting `If-Match` (or sending `If-Match: *`) applies the change unconditionally.

### Live updates (`GET api/events` — Server-Sent Events)

`GET api/events` opens a `text/event-stream` SSE connection for the authenticated user (sending `X-Accel-Buffering: no` for reverse proxies). Whenever any client (another browser tab, Jarvis, or a script) modifies that user's projects, the server emits:

```
event: projects_changed
data: {"ts": 1796822252663}
```

A `: keepalive` comment is sent every 25 seconds. The web app subscribes automatically while signed in and refreshes the board when idle.

### History & Snapshots

Every mutation is appended to a per-user operation log (`data/users/<user>/history/operations.jsonl`) with author (browser session or API token name), timestamp, operation name, summary, and previous state. A daily snapshot is automatically saved once per UTC day (`snapshots/YYYY-MM-DD.json`). Retention defaults to 30 days for operations (`PROJECT_HUB_HISTORY_OP_DAYS`) and 90 days for snapshots (`PROJECT_HUB_HISTORY_SNAPSHOT_DAYS`).

| Method & path | Query / Body | Response | Notes |
| --- | --- | --- | --- |
| `GET api/history` | `?limit=50&project_id=...` | `200 { operations, snapshots }` | Lists recent operations (newest first) and available daily snapshots. |
| `POST api/history/operations/{op_id}/undo` | `{}` | `200 { status, entry, projects }` | Reverts a single operation and records a `history.undo` entry. |
| `POST api/history/snapshots/{snapshot_id}/restore` | `{}` | `200 { status, entry, projects }` | Restores all projects from a daily snapshot and records a `history.restore` entry (which can itself be undone). |

### `GET api/settings`

Returns the user's settings:

```json
{ "archiveDoneAfterDays": 14, "theme": "light" }
```

| Field | Type | Default | Notes |
| --- | --- | --- | --- |
| `archiveDoneAfterDays` | integer, 0–3650 | `14` | Done tasks older than this are archived. `0` = never. |
| `theme` | `"light"` \| `"dark"` | `"light"` | Web app theme. |

### `PUT api/settings`

Replaces the user's settings with the body (same shape; omitted fields get their defaults). Returns the stored settings. `422` on invalid values, `500` if they could not be written.

### Auth endpoints (reference)

| Method & path | Auth | Purpose |
| --- | --- | --- |
| `POST api/auth/device/code` | none | Start device flow (§2.1) |
| `POST api/auth/device/token` | none | Poll for the token (§2.1) |
| `GET api/auth/me` | token | Current user (§2.2) |
| `POST api/auth/login`, `POST api/auth/logout` | — | Browser session (cookie). **Don't use from tools.** |
| `GET api/auth/device/{user_code}`, `POST api/auth/device/approve` | browser session | Used by the web app to approve devices. API tokens get `403`. |

---

## 5. Errors

| Status | Body | Meaning / what to do |
| --- | --- | --- |
| `400` | `{"error": "..."}` | Device-flow polling only (§2.1). |
| `401` | `{"detail": "Not authenticated"}` | Token missing, invalid or revoked → log in again. |
| `403` | `{"detail": "Browser session required"}` | Endpoint reserved for the web app. |
| `422` | `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}` | Validation error (FastAPI format). `loc` points to the bad field, e.g. `["body", 0, "columns", 1, "tasks", 0, "id"]`. |
| `500` | `{"detail": "..."}` | Server could not save. Retry later; nothing was changed. |
| `413` | (nginx HTML) | Body over 10 MB, when deployed behind nginx. |

---

## 6. Recipes (granular API)

The examples use Python with `requests`.

```python
import os, requests

BASE = os.environ.get("PROJECT_HUB_URL", "http://localhost:9998/").rstrip("/") + "/"
TOKEN = os.environ["PROJECT_HUB_TOKEN"]
S = requests.Session()
S.headers["Authorization"] = f"Bearer {TOKEN}"

# Create a project
project = S.post(BASE + "api/projects", json={"name": "Website"}).json()

# Add a task to "todo"
task = S.post(
    BASE + f"api/projects/{project['id']}/columns/todo/tasks",
    json={"content": "Fix footer links", "color": "#475569"},
).json()

# Update only changed fields
S.patch(
    BASE + f"api/projects/{project['id']}/tasks/{task['id']}",
    json={"description": "Check mobile layout"},
)

# Move task to "done" (server stamps completedAt and activates the project)
S.post(
    BASE + f"api/projects/{project['id']}/tasks/{task['id']}/move",
    json={"column": "done", "before": None},
)

# Delete a task
S.delete(BASE + f"api/projects/{project['id']}/tasks/{task['id']}")
```

---

## 7. Suggested tool surface for an agent

A small set of high-level operations, each doing one read-modify-write, works better than exposing raw `POST api/projects`:

| Tool | Input | Notes |
| --- | --- | --- |
| `list_projects` | `include_archived?` | Return id, name, status and task counts per column. Avoid dumping everything. |
| `get_project` | `project` (name or id) | Full columns and tasks. |
| `create_project` | `name` | Three default columns, `not_started`. |
| `add_task` | `project`, `content`, `column?` (default first column), `description?`, `color?`, `icon?`, `checklist?` | |
| `update_task` | `project`, `task_id`, fields to change | Only overwrite the provided fields. |
| `move_task` | `project`, `task_id`, `column`, `position?` | Apply the status rule. |
| `set_checklist_item` | `project`, `task_id`, `index` or `text`, `completed` | |
| `delete_task` | `project`, `task_id` | Confirm with the user first. |
| `set_project_status` | `project`, `status` | |

Guidelines:

- Resolve projects and columns by name case-insensitively, and ask the user when a name is ambiguous.
- Ask the user to confirm before deleting tasks or projects.
- Never send a list you didn't just fetch.
- On `401`, run the device flow again. On `422`, report the `loc`/`msg` and fix the payload instead of retrying blindly.
