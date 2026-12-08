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

### Status rules (applied by the web app, not the server)

The server stores whatever `status` it receives. To behave like the UI:

- New projects start as `not_started`.
- A `not_started` project becomes `active` as soon as any task is in a column other than the first one. If your tool moves a task out of the first column, set `status` to `"active"`.
- `archived` projects are hidden from the main list. Don't add tasks to them unless the user asks.

### Task archive rules (applied by the web app, not the server)

- When a task enters the `done` column, its `completedAt` is set to the current time. Moving it out clears it.
- Done tasks whose `completedAt` is older than the user's `archiveDoneAfterDays` setting (§4) move from the `done` column to the project's `archivedTasks`, newest first. `0` disables this.
- Restoring a task moves it back to the top of `done` with a fresh `completedAt`.

---

## 4. Endpoints

### `GET api/health`

No auth. Returns `200 {"status": "ok"}`. Use it for connectivity checks.

### `GET api/projects`

Returns **all** of the user's projects (`Project[]`), both active and archived, as in the example above.

### `POST api/projects`

**Replaces the user's entire project list** with the request body (`Project[]`).

- The request must contain every project you want to keep. A project missing from the body is **deleted**.
- `200` returns `{"status": "success", "count": <number of projects stored>}`.
- `422` means the body failed validation, and nothing was changed. See §5.
- `500` means the data could not be written, and nothing was changed. The body is `{"detail": "Failed to save projects: ..."}`.
- Writes are atomic: the stored data is either the old list or the new one, never a mix.
- Fields not in the data model (§3) are **silently dropped**, so you can't store extra metadata on projects or tasks.

There are no per-project or per-task endpoints. Every change is a read-modify-write of the whole list (§6).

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

## 6. How to change data safely

Because `POST api/projects` replaces everything, follow this pattern for **every** change:

1. `GET api/projects` immediately before the change. Never reuse a list fetched earlier.
2. Change the list in memory. Keep every project, column, task and field you don't intend to change.
3. `POST api/projects` with the **whole** list.
4. Keep the gap between 1 and 3 as short as possible, and don't run several writes in parallel. Serialize them.

**Concurrency caveat.** The web app keeps the list in memory and also sends the whole list whenever the user edits something. If a browser tab is open while your tool writes, the next edit in that tab overwrites the tool's change, because last write wins. There is no versioning or ETag yet. Mitigations:

- Tell the user to reload the web page after the tool makes changes.
- After writing, a tool may re-`GET` later to confirm the change is still there.

### Recipes

The examples use Python with `requests`.

```python
import os, time, requests

BASE = os.environ.get("PROJECT_HUB_URL", "http://localhost:9998/").rstrip("/") + "/"
TOKEN = os.environ["PROJECT_HUB_TOKEN"]
S = requests.Session()
S.headers["Authorization"] = f"Bearer {TOKEN}"

def get_projects():
    r = S.get(BASE + "api/projects", timeout=15); r.raise_for_status(); return r.json()

def save_projects(projects):
    r = S.post(BASE + "api/projects", json=projects, timeout=15); r.raise_for_status(); return r.json()

def find_project(projects, name_or_id):
    key = name_or_id.casefold()
    return next(p for p in projects if p["id"] == name_or_id or p["name"].casefold() == key)

def find_column(project, title_or_id):
    key = title_or_id.casefold()
    return next(c for c in project["columns"] if c["id"] == title_or_id or c["title"].casefold() == key)

def new_task_id(project):
    used = {t["id"] for c in project["columns"] for t in c["tasks"]}
    tid = int(time.time() * 1000)
    while tid in used:
        tid += 1
    return tid
```

**Create a project**

```python
projects = get_projects()
projects.append({
    "id": str(int(time.time() * 1000)),
    "name": "New project",
    "status": "not_started",
    "columns": [
        {"id": "todo", "title": "To Do", "tasks": []},
        {"id": "doing", "title": "Doing", "tasks": []},
        {"id": "done", "title": "Done", "tasks": []},
    ],
})
save_projects(projects)
```

**Add a task**

```python
projects = get_projects()
p = find_project(projects, "Website")
find_column(p, "To Do")["tasks"].append({
    "id": new_task_id(p), "content": "Fix footer links", "description": "", "notes": "",
    "color": "#475569", "icon": "", "checklistTitle": "Todos :", "checklist": [],
})
save_projects(projects)
```

**Move a task** (e.g. to Done)

```python
projects = get_projects()
p = find_project(projects, "Website")
src = next(c for c in p["columns"] if any(t["id"] == task_id for t in c["tasks"]))
task = next(t for t in src["tasks"] if t["id"] == task_id)
src["tasks"].remove(task)
find_column(p, "Done")["tasks"].append(task)
if p["status"] == "not_started" and any(c["tasks"] for c in p["columns"][1:]):
    p["status"] = "active"
save_projects(projects)
```

**Tick a checklist item, edit, archive, delete.** Use the same pattern: find the object, change it in place, and save the whole list. To delete a project, remove it from the list. To archive one, set `status` to `"archived"`.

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
