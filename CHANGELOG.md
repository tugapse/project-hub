# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.6.0] - 2026-12-12

### Added
- **Main ↔ Shadow offline-first sync.** Run a local Shadow instance on a workstation/laptop that mirrors a Main server (e.g., Raspberry Pi), queues local mutations durably in a per-user outbox (`sync/outbox.jsonl`) while offline, and syncs automatically when the Main server becomes reachable.
- **3-way field-level auto-merge & conflict resolution.** Disjoint concurrent edits to the same task or project auto-merge cleanly on reconnect; genuine same-field conflicts are isolated in `sync/conflicts.json` without blocking unrelated projects and surfaced in a side-by-side **Shadow Sync Conflicts** modal (`Keep server version` / `Keep local version`).
- **Main server idempotency & conditional pull.** Added `X-Idempotency-Key` response caching (`sync_idempotency.json`) on write endpoints and `ETag` / `If-None-Match` (`304 Not Modified`) on `GET /api/projects`.
- **Sync API, SSE & CLI.** Added `GET api/sync/status`, `POST api/sync/now`, `GET api/sync/conflicts`, `POST api/sync/conflicts/{id}/resolve`, real-time `sync_status_changed` SSE updates, header Shadow/Offline/Conflict status pills, and `python -m server sync link|status|now|unlink` using Device Flow authentication.
- **Local Shadow installer.** Added rootless `deploy/install-shadow.sh` (`systemd --user` service `project-hub-shadow.service` + `~/.local/bin/project-hub-shadow` wrapper) and documentation in `deploy/README.md`.

## [0.5.2] - 2026-12-12

### Added
- **Mobile view (`≤ 768px`).** Column tab bar (`To Do`, `Doing`, `Done` with counts) showing one full-width column at a time, slide-over drawer sidebar with backdrop (collapsed by default on mobile and auto-closing on project selection), compact responsive header, stacked conflict modal, and a quick-move column bar inside the task detail modal.

## [0.5.1] - 2026-12-12

### Changed
- Replaced the default Angular favicon with a custom Project Hub Kanban icon (`favicon.svg` + multi-size `favicon.ico`).

## [0.5.0] - 2026-12-12

### Added
- **Granular API.** Per-element endpoints for projects (`GET`/`POST`/`PATCH`/`DELETE api/projects/{pid}`, `POST .../move`), columns (`POST`/`PATCH`/`DELETE`/`move`), and tasks (`POST .../columns/{cid}/tasks`, `PATCH`/`DELETE api/projects/{pid}/tasks/{tid}`, `POST .../move`, `POST .../tasks/archive`, `POST .../restore`). Moving a task before a deleted/missing reference task falls back to the end of the target column.
- **Data versioning & history.** Per-user append-only operation log (`data/users/<user>/history/operations.jsonl`) recording author (web session or API token name), timestamp, summary, and previous state, plus automatic daily snapshots (`snapshots/YYYY-MM-DD.json`) and configurable retention (`PROJECT_HUB_HISTORY_OP_DAYS`, `PROJECT_HUB_HISTORY_SNAPSHOT_DAYS`).
- **History endpoints & UI.** `GET api/history`, `POST api/history/operations/{op_id}/undo`, and `POST api/history/snapshots/{snapshot_id}/restore` (undo/restore actions are also logged), with a **History** modal in the header (Activity and Snapshots tabs).
- **Optimistic concurrency (`If-Match` & `409`).** Monotonic `revision` and `ETag` on projects and tasks; `PATCH`, `move`, and `DELETE` validate `If-Match` and return `409 Conflict` with the current server value when stale. The UI displays a conflict dialog to keep the server version or overwrite.
- **Live updates.** Server-Sent Events stream (`GET api/events` with `X-Accel-Buffering: no`) plus focus/visibility/periodic refresh to keep open tabs synchronized automatically.

### Changed
- Server now enforces business rules on granular writes (`completedAt` stamped/cleared when entering/leaving `done`, `not_started` projects auto-promoted to `active` when a task leaves the first column).
- `ProjectStore` uses optimistic granular updates with rollback on error instead of a debounced full-list save.
- Bulk `POST api/projects` (array body) is now deprecated (`Deprecation: true` header).
- Updated `docs/API.md`, `examples/project_hub_client.py`, and `Makefile` test target.

### Fixed
- Lowered sidebar (`100`) and sidebar collapse toggle (`101`) `z-index` below modal backdrops (`1000+`).

## [0.4.1] - 2026-12-08

### Added
- Archive done tasks manually, without waiting for the archive period: an archive button on done task cards and in the task dialog, and "Archive all" in the Done column header. Only tasks in Done can be archived.

## [0.4.0] - 2026-12-08

### Added
- **Task archive.** Done tasks are archived automatically after a number of days (default 14, `0` = never). Tasks record when they were completed (`completedAt`), and archived tasks are kept per project (`archivedTasks`).
- "Archived" toggle in the Done column header to show archived tasks, with restore, edit and delete.
- **User settings.** Per-user settings stored on the server (`GET`/`PUT api/settings`) and a Settings dialog in the header, with the archive period and the theme. The theme now follows the user across devices.
- `deploy/install.sh` backs up the data to `/opt/project-hub-backups` before every update and keeps the newest 10. `deploy/README.md` explains how to restore one.
- API documentation for tools and agents (`docs/API.md`).

### Changed
- Colors come from the shared `base-theme` package.

### Fixed
- Board columns fit the window and scroll, instead of growing past it.
- Sign-in routes were missing in 0.3.0, so nobody could log in, and saved projects went to a shared database instead of the user's.
- JSON load errors are logged instead of silently returning no projects.

### Upgrading
- Tasks already in Done are stamped with the time of the first load after the upgrade, so they are archived only after the archive period from then.

## [0.3.0] - 2026-11-15

### Added
- **Login.** Browser sign-in with an HttpOnly session cookie (30 days). Failed attempts are rate limited per client.
- **API access from code.** Bearer tokens obtained via a device flow (like `gh auth login`): the script shows a link and a code, and you approve it in the browser. See `examples/project_hub_client.py`.
- **Multiple users.** Each user has their own projects, stored in `data/users/<id>/`. Users never see each other's data.
- **User management CLI.** `python -m server users add|list|passwd|remove` and `tokens list|revoke`. Changes apply to a running server without a restart, and removed users' data is moved to `data/deleted/`.
- **Deploy scripts.** `deploy/install.sh` installs or updates the app as a hardened systemd service. `deploy/setup-nginx.sh` publishes it under `/hub/` without touching other nginx proxies. See `deploy/README.md`.
- Confirmation dialog before deleting projects, tasks and checklist items.
- "Not started" projects get their own section in the sidebar, with status icons. Dragging a project between sections changes its status.
- Three-state project status switch (not started / active / archived) in the header. New projects start as "not started" and become active once a task leaves the first column.
- Sync indicator in the header. Saves are debounced and sent in order.
- Drag and drop to reorder projects and checklist items.
- `--help` in `build.sh`, `run.sh`, `run-dev.sh` and the deploy scripts.

### Changed
- Code is organized into `src/server` (a Python package, `python -m server`) and `src/client` (Angular, split into `core/` and `features/`).
- API routes moved under `/api`. In development, `ng serve` proxies them instead of relying on CORS.
- The client uses relative URLs, so it works behind a sub-path such as `/hub/`.
- `run-dev.sh` runs the backend and the Angular dev server together with colored output, and stops both if either exits. `run.sh` runs only the server, which also serves the built client.
- `build.sh` can run from any folder, uses `npm ci` and accepts `PROJECT_HUB_BASE_HREF`.
- The `PROJECT_HUB_DATA_DIR` environment variable replaces `PROJECT_HUB_JSON_FILE`.

### Fixed
- "Not started" projects were dropped when saving.
- A failed save could corrupt the data files. Writes are now atomic, and a failed save returns HTTP 500.

### Upgrading
- On the first start, the single-user `auth.json` and `data/projects*.json` are migrated automatically to the new multi-user layout. The existing user keeps their projects and tokens.
- Create additional accounts with `python -m server users add <name>`, or `sudo project-hub users add <name>` on a deployed server.

## [0.1.2] - 2026-06-16

### Added
- Project status toggle in the header and main view.

### Changed
- Archived projects are no longer selected automatically on startup.

## [0.1.1] - 2026-05-25

### Changed
- `build.sh` checks for the required system dependencies.

### Fixed
- The client could not reach the API when served from a sub-path.

## [0.1.0] - 2026-05-22

### Added
- Kanban board with To Do / Doing / Done columns and drag and drop between them.
- Task detail modal with description, notes, color, icon and a checklist with progress.
- Project sidebar, collapsible, with archived projects.
- Light and dark themes.
- FastAPI server with Pydantic models and JSON file storage, with active and archived projects in separate files. The server also serves the built client.
- `build.sh` to set up the Python environment and build the client.

[Unreleased]: https://github.com/tugapse/project-hub/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/tugapse/project-hub/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/tugapse/project-hub/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/tugapse/project-hub/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/tugapse/project-hub/releases/tag/v0.1.0
