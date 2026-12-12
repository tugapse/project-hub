import { HttpErrorResponse } from '@angular/common/http';
import { DestroyRef, Injectable, effect, inject, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Observable, Subject, catchError, concatMap, map, of } from 'rxjs';

import { Column, DONE_COLUMN_ID, Project, ProjectStatus, ShadowSyncState, SyncState, Task } from '../models';
import { ApiService, TaskPatchPayload } from '../services/api.service';
import { AuthService } from '../services/auth.service';
import { archiveDoneTasksNow, restoreArchivedTask } from './done-tasks';
import { SettingsStore } from './settings.store';
import { SyncStore } from './sync.store';

/** Prefix of the localStorage key that remembers each user's last opened project. */
const LAST_PROJECT_KEY = 'last-project-id';
/** How often open tabs look for done tasks to archive. */
const ARCHIVE_CHECK_MS = 60 * 60 * 1000;
/** How often open tabs silently pull fresh state from the server. */
const REFRESH_INTERVAL_MS = 30_000;
const DAY_MS = 24 * 60 * 60 * 1000;

export interface SyncConflict {
  kind: 'task' | 'project';
  label: string;
  action: string;
  serverSummary: string;
  localSummary: string;
  keepServer: () => void;
  retryForce: () => void;
}

interface PendingMutation {
  run: () => Observable<unknown>;
  onSuccess?: (result: unknown) => void;
  onConflict?: (current: unknown) => SyncConflict;
  rollback: () => void;
}

/**
 * Single source of truth for projects and their sync state.
 *
 * Each action applies an optimistic update locally and queues its granular API
 * request in order with `If-Match` revision headers. On 409 conflict, the local
 * view updates to the server's latest version and surfaces a conflict choice.
 */
@Injectable({ providedIn: 'root' })
export class ProjectStore {
  private api = inject(ApiService);
  private auth = inject(AuthService);
  private settings = inject(SettingsStore);
  private shadowSync = inject(SyncStore);

  readonly projects = signal<Project[]>([]);
  readonly currentProject = signal<Project | null>(null);
  readonly syncState = signal<SyncState>('synced');
  readonly conflict = signal<SyncConflict | null>(null);
  /** True once the signed-in user's projects arrived from the server. */
  private readonly loaded = signal(false);

  private mutations$ = new Subject<PendingMutation>();
  private inFlight = 0;
  private eventSource: EventSource | null = null;
  private refreshDebounce: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    const destroyRef = inject(DestroyRef);

    // Archive stale done tasks once both projects and settings are in, and whenever the setting changes.
    effect(() => {
      if (this.loaded() && this.settings.loaded()) {
        this.settings.settings().archiveDoneAfterDays;
        untracked(() => this.archiveDoneTasks());
      }
    });

    // Keep an SSE connection open while authenticated so changes from other tabs/tools appear immediately.
    effect(() => {
      if (this.auth.status() === 'authenticated') {
        untracked(() => this.connectEvents());
      } else {
        untracked(() => this.disconnectEvents());
      }
    });

    const archiveTimer = setInterval(() => this.archiveDoneTasks(), ARCHIVE_CHECK_MS);
    const refreshTimer = setInterval(() => this.refresh(), REFRESH_INTERVAL_MS);

    const onFocus = () => this.refresh();
    const onVisibility = () => {
      if (document.visibilityState === 'visible') this.refresh();
    };
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onVisibility);

    destroyRef.onDestroy(() => {
      clearInterval(archiveTimer);
      clearInterval(refreshTimer);
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onVisibility);
      this.disconnectEvents();
    });

    this.mutations$
      .pipe(
        concatMap((mutation) =>
          mutation.run().pipe(
            map((result) => ({ ok: true as const, result, error: null, mutation })),
            catchError((error) => of({ ok: false as const, result: null, error, mutation })),
          ),
        ),
        takeUntilDestroyed(destroyRef),
      )
      .subscribe(({ ok, result, error, mutation }) => {
        this.inFlight = Math.max(0, this.inFlight - 1);
        if (ok) {
          mutation.onSuccess?.(result);
          if (this.inFlight === 0) {
            this.syncState.set('synced');
          }
        } else {
          mutation.rollback();
          if (
            error instanceof HttpErrorResponse &&
            error.status === 409 &&
            error.error?.code === 'revision_conflict' &&
            mutation.onConflict
          ) {
            this.conflict.set(mutation.onConflict(error.error.current));
            this.syncState.set('synced');
          } else {
            this.syncState.set('error');
          }
        }
      });
  }

  private get lastProjectKey(): string {
    return `${LAST_PROJECT_KEY}:${this.auth.username() ?? ''}`;
  }

  load() {
    this.projects.set([]);
    this.currentProject.set(null);
    this.loaded.set(false);
    this.api.fetchProjects().subscribe((projects) => {
      this.projects.set(projects);
      this.loaded.set(true);
      const lastId = localStorage.getItem(this.lastProjectKey);
      if (lastId) {
        const project = projects.find((p) => p.id === lastId) ?? projects[0] ?? null;
        if (project && project.status !== ProjectStatus.ARCHIVED) {
          this.select(project);
        }
      }
    });
  }

  /** Silently refreshes projects from the server when idle and authenticated. */
  refresh() {
    if (!this.loaded() || this.inFlight > 0 || this.conflict() || this.auth.status() !== 'authenticated') {
      return;
    }
    this.api.fetchProjects().subscribe({
      next: (projects) => {
        if (this.inFlight === 0 && !this.conflict()) {
          this.replaceAll(projects);
        }
      },
      error: () => {
        // Silent background refresh ignores transient errors.
      },
    });
  }

  private connectEvents() {
    if (this.eventSource || typeof EventSource === 'undefined') return;
    const source = new EventSource('api/events');
    source.addEventListener('projects_changed', () => {
      if (this.refreshDebounce) clearTimeout(this.refreshDebounce);
      this.refreshDebounce = setTimeout(() => this.refresh(), 150);
    });
    source.addEventListener('sync_status_changed', (ev: MessageEvent) => {
      try {
        const snap = JSON.parse(ev.data) as ShadowSyncState;
        this.shadowSync.applyStatusEvent(snap);
      } catch {
        this.shadowSync.refresh();
      }
    });
    this.eventSource = source;
  }

  private disconnectEvents() {
    if (this.refreshDebounce) {
      clearTimeout(this.refreshDebounce);
      this.refreshDebounce = null;
    }
    if (this.eventSource) {
      this.eventSource.close();
      this.eventSource = null;
    }
  }

  // --- Projects ---

  select(project: Project) {
    this.currentProject.set(project);
    if (project.status !== ProjectStatus.ARCHIVED) {
      localStorage.setItem(this.lastProjectKey, project.id);
    }
  }

  /** Replaces all projects in memory (used after history undo/restore or refresh). */
  replaceAll(projects: Project[]) {
    const currentId = this.currentProject()?.id ?? null;
    this.projects.set(projects);
    const nextCurrent = currentId
      ? projects.find((p) => p.id === currentId) ?? projects[0] ?? null
      : projects[0] ?? null;
    this.currentProject.set(nextCurrent);
  }

  add(name: string) {
    name = name.trim();
    if (!name) return;
    const optimistic: Project = {
      id: Date.now().toString(),
      name,
      columns: [
        { id: 'todo', title: 'To Do', tasks: [] },
        { id: 'doing', title: 'Doing', tasks: [] },
        { id: 'done', title: 'Done', tasks: [] },
      ],
      status: ProjectStatus.NOT_STARTED,
      archivedTasks: [],
      revision: 1,
    };
    const rollback = this.captureSnapshot();
    this.projects.update((list) => [...list, optimistic]);
    this.select(optimistic);

    this.enqueue({
      run: () => this.api.createProject({ id: optimistic.id, name, status: optimistic.status }),
      onSuccess: (created) => this.replaceProject(optimistic.id, created as Project),
      rollback,
    });
  }

  rename(project: Project, newName: string, force = false) {
    const trimmed = newName.trim();
    if (!trimmed || trimmed === project.name) return;
    const expectedRev = force ? undefined : project.revision;
    const rollback = this.captureSnapshot();
    project.name = trimmed;
    this.notifyProjectsChanged();

    this.enqueue({
      run: () => this.api.updateProject(project.id, { name: trimmed }, expectedRev),
      onSuccess: (updated) => this.replaceProject(project.id, updated as Project),
      onConflict: (raw) => {
        const server = raw as Project;
        this.replaceProject(project.id, server);
        return {
          kind: 'project',
          label: server.name,
          action: 'rename project',
          serverSummary: `Name: "${server.name}" (status: ${server.status})`,
          localSummary: `Name: "${trimmed}"`,
          keepServer: () => this.conflict.set(null),
          retryForce: () => {
            this.conflict.set(null);
            const latest = this.projects().find((p) => p.id === project.id);
            if (latest) this.rename(latest, trimmed, true);
          },
        };
      },
      rollback,
    });
  }

  setStatus(project: Project, status: ProjectStatus, force = false) {
    if (project.status === status) return;
    const expectedRev = force ? undefined : project.revision;
    const rollback = this.captureSnapshot();
    project.status = status;
    this.notifyProjectsChanged();

    this.enqueue({
      run: () => this.api.updateProject(project.id, { status }, expectedRev),
      onSuccess: (updated) => this.replaceProject(project.id, updated as Project),
      onConflict: (raw) => {
        const server = raw as Project;
        this.replaceProject(project.id, server);
        return {
          kind: 'project',
          label: server.name,
          action: 'change project status',
          serverSummary: `Status: ${server.status}`,
          localSummary: `Status: ${status}`,
          keepServer: () => this.conflict.set(null),
          retryForce: () => {
            this.conflict.set(null);
            const latest = this.projects().find((p) => p.id === project.id);
            if (latest) this.setStatus(latest, status, true);
          },
        };
      },
      rollback,
    });
  }

  moveProject(project: Project, beforeId: string | null, status: ProjectStatus, force = false) {
    const expectedRev = force ? undefined : project.revision;
    const rollback = this.captureSnapshot();
    const list = [...this.projects()];
    const fromIdx = list.findIndex((p) => p.id === project.id);
    if (fromIdx === -1) return;
    const [moved] = list.splice(fromIdx, 1);
    moved.status = status;
    const targetIdx = beforeId ? list.findIndex((p) => p.id === beforeId) : -1;
    if (targetIdx !== -1) {
      list.splice(targetIdx, 0, moved);
    } else {
      list.push(moved);
    }
    this.projects.set(list);

    this.enqueue({
      run: () => this.api.moveProject(project.id, { before: beforeId, status }, expectedRev),
      onSuccess: (updated) => this.replaceProject(project.id, updated as Project),
      onConflict: (raw) => {
        const server = raw as Project;
        this.replaceProject(project.id, server);
        return {
          kind: 'project',
          label: server.name,
          action: 'move project',
          serverSummary: `Status: ${server.status} (rev ${server.revision})`,
          localSummary: `Move to status: ${status}`,
          keepServer: () => this.conflict.set(null),
          retryForce: () => {
            this.conflict.set(null);
            const latest = this.projects().find((p) => p.id === project.id);
            if (latest) this.moveProject(latest, beforeId, status, true);
          },
        };
      },
      rollback,
    });
  }

  delete(project: Project, force = false) {
    const expectedRev = force ? undefined : project.revision;
    const rollback = this.captureSnapshot();
    const remaining = this.projects().filter((p) => p.id !== project.id);
    this.projects.set(remaining);
    if (this.currentProject()?.id === project.id) {
      this.currentProject.set(remaining[0] ?? null);
    }

    this.enqueue({
      run: () => this.api.deleteProject(project.id, expectedRev),
      onConflict: (raw) => {
        const server = raw as Project;
        this.replaceProject(project.id, server);
        return {
          kind: 'project',
          label: server.name,
          action: 'delete project',
          serverSummary: `Project "${server.name}" was updated on the server (rev ${server.revision}).`,
          localSummary: 'Delete project',
          keepServer: () => this.conflict.set(null),
          retryForce: () => {
            this.conflict.set(null);
            const latest = this.projects().find((p) => p.id === project.id);
            if (latest) this.delete(latest, true);
          },
        };
      },
      rollback,
    });
  }

  // --- Tasks ---

  addTask(project: Project, column: Column, content: string) {
    const trimmed = content.trim();
    if (!trimmed) return;
    const rollback = this.captureSnapshot();
    const task: Task = {
      id: Date.now(),
      content: trimmed,
      description: '',
      color: '#475569',
      icon: '',
      checklistTitle: 'Todo :',
      checklist: [],
      notes: '',
      completedAt: column.id === DONE_COLUMN_ID ? new Date().toISOString() : null,
      revision: 1,
    };
    column.tasks.push(task);
    if (project.status === ProjectStatus.NOT_STARTED && hasStarted(project)) {
      project.status = ProjectStatus.ACTIVE;
    }
    this.notifyProjectsChanged();

    this.enqueue({
      run: () =>
        this.api.createTask(project.id, column.id, {
          id: task.id,
          content: task.content,
          description: task.description,
          color: task.color,
          icon: task.icon,
          checklistTitle: task.checklistTitle,
          checklist: task.checklist,
          notes: task.notes,
        }),
      onSuccess: (res) => {
        const { task: saved, projectStatus } = res as { task: Task; projectStatus: ProjectStatus | null };
        this.reconcileTask(project.id, task.id, saved, projectStatus);
      },
      rollback,
    });
  }

  moveTask(
    project: Project,
    task: Task,
    targetColumnId: string,
    beforeTaskId: number | null,
    force = false,
  ) {
    const targetCol = project.columns.find((c) => c.id === targetColumnId);
    if (!targetCol) return;
    const expectedRev = force ? undefined : task.revision;
    const rollback = this.captureSnapshot();

    for (const col of project.columns) {
      const idx = col.tasks.findIndex((t) => t.id === task.id);
      if (idx !== -1) {
        col.tasks.splice(idx, 1);
        break;
      }
    }

    const insertIdx = beforeTaskId !== null ? targetCol.tasks.findIndex((t) => t.id === beforeTaskId) : -1;
    if (insertIdx !== -1) {
      targetCol.tasks.splice(insertIdx, 0, task);
    } else {
      targetCol.tasks.push(task);
    }

    if (targetColumnId === DONE_COLUMN_ID) {
      task.completedAt ||= new Date().toISOString();
    } else {
      task.completedAt = null;
    }
    if (project.status === ProjectStatus.NOT_STARTED && hasStarted(project)) {
      project.status = ProjectStatus.ACTIVE;
    }
    this.notifyProjectsChanged();

    this.enqueue({
      run: () => this.api.moveTask(project.id, task.id, targetColumnId, beforeTaskId, expectedRev),
      onSuccess: (res) => {
        const { task: saved, projectStatus } = res as { task: Task; projectStatus: ProjectStatus | null };
        this.reconcileTask(project.id, task.id, saved, projectStatus);
      },
      onConflict: (raw) => {
        const server = raw as Task;
        this.reconcileTask(project.id, task.id, server, null);
        return {
          kind: 'task',
          label: server.content,
          action: `move task to "${targetCol.title}"`,
          serverSummary: describeTask(server),
          localSummary: `Move "${task.content}" to ${targetCol.title}`,
          keepServer: () => {
            this.conflict.set(null);
            this.refresh();
          },
          retryForce: () => {
            this.conflict.set(null);
            const latestProj = this.projects().find((p) => p.id === project.id);
            const latestTask = latestProj ? findTaskInProject(latestProj, task.id) : null;
            if (latestProj && latestTask) {
              this.moveTask(latestProj, latestTask, targetColumnId, beforeTaskId, true);
            }
          },
        };
      },
      rollback,
    });
  }

  updateTask(updated: Task, force = false) {
    const project = this.currentProject();
    if (!project) return;

    const existing = findTaskInProject(project, updated.id);
    if (!existing) return;

    const patch = diffTask(existing, updated);
    if (Object.keys(patch).length === 0) return;

    const expectedRev = force ? undefined : existing.revision;
    const rollback = this.captureSnapshot();
    replaceTaskInProject(project, updated.id, updated);
    this.notifyProjectsChanged();

    this.enqueue({
      run: () => this.api.updateTask(project.id, updated.id, patch, expectedRev),
      onSuccess: (saved) => this.reconcileTask(project.id, updated.id, saved as Task, null),
      onConflict: (raw) => {
        const server = raw as Task;
        this.reconcileTask(project.id, updated.id, server, null);
        return {
          kind: 'task',
          label: server.content,
          action: 'save task edits',
          serverSummary: describeTask(server),
          localSummary: describeTask(updated),
          keepServer: () => this.conflict.set(null),
          retryForce: () => {
            this.conflict.set(null);
            this.updateTask({ ...updated, revision: server.revision }, true);
          },
        };
      },
      rollback,
    });
  }

  deleteTask(project: Project, task: Task, force = false) {
    const expectedRev = force ? undefined : task.revision;
    const rollback = this.captureSnapshot();
    let removed = false;
    for (const col of project.columns) {
      const idx = col.tasks.findIndex((t) => t.id === task.id);
      if (idx !== -1) {
        col.tasks.splice(idx, 1);
        removed = true;
        break;
      }
    }
    if (!removed) {
      const idx = project.archivedTasks.findIndex((t) => t.id === task.id);
      if (idx !== -1) {
        project.archivedTasks.splice(idx, 1);
        removed = true;
      }
    }
    if (!removed) return;
    this.notifyProjectsChanged();

    this.enqueue({
      run: () => this.api.deleteTask(project.id, task.id, expectedRev),
      onConflict: (raw) => {
        const server = raw as Task;
        this.reconcileTask(project.id, task.id, server, null);
        return {
          kind: 'task',
          label: server.content,
          action: 'delete task',
          serverSummary: describeTask(server),
          localSummary: `Delete "${task.content}"`,
          keepServer: () => this.conflict.set(null),
          retryForce: () => {
            this.conflict.set(null);
            const latestProj = this.projects().find((p) => p.id === project.id);
            const latestTask = latestProj ? findTaskInProject(latestProj, task.id) : null;
            if (latestProj && latestTask) {
              this.deleteTask(latestProj, latestTask, true);
            }
          },
        };
      },
      rollback,
    });
  }

  /** Moves stale done tasks of every project to its archive, per the user's settings. */
  archiveDoneTasks() {
    if (!this.loaded() || !this.settings.loaded()) return;
    const days = this.settings.settings().archiveDoneAfterDays;
    if (days <= 0) return;

    const cutoff = Date.now() - days * DAY_MS;
    for (const project of this.projects()) {
      const done = project.columns.find((c) => c.id === DONE_COLUMN_ID);
      if (!done) continue;
      const hasStale = done.tasks.some((t) => t.completedAt && Date.parse(t.completedAt) <= cutoff);
      if (!hasStale) continue;

      const rollback = this.captureSnapshot();
      this.enqueue({
        run: () => this.api.archiveTasks(project.id, { older_than_days: days }),
        onSuccess: (updated) => this.replaceProject(project.id, updated as Project),
        rollback,
      });
    }
  }

  /** Archives done tasks now, without waiting for the archive period. */
  archiveTasks(project: Project, tasks: Task[]) {
    const ids = tasks.map((t) => t.id);
    const rollback = this.captureSnapshot();
    if (!archiveDoneTasksNow(project, ids, new Date())) return;
    this.notifyProjectsChanged();

    this.enqueue({
      run: () => this.api.archiveTasks(project.id, { task_ids: ids }),
      onSuccess: (updated) => this.replaceProject(project.id, updated as Project),
      rollback,
    });
  }

  restoreTask(project: Project, task: Task) {
    const rollback = this.captureSnapshot();
    if (!restoreArchivedTask(project, task.id, new Date())) return;
    this.notifyProjectsChanged();

    this.enqueue({
      run: () => this.api.restoreTask(project.id, task.id),
      onSuccess: (saved) => this.reconcileTask(project.id, task.id, saved as Task, null),
      rollback,
    });
  }

  // --- Internal helpers ---

  private enqueue(mutation: PendingMutation) {
    this.inFlight += 1;
    this.syncState.set('syncing');
    this.mutations$.next(mutation);
  }

  private captureSnapshot(): () => void {
    const prevProjects = structuredClone(this.projects());
    const prevCurrentId = this.currentProject()?.id ?? null;
    return () => {
      this.projects.set(prevProjects);
      this.currentProject.set(prevCurrentId ? prevProjects.find((p) => p.id === prevCurrentId) ?? null : null);
    };
  }

  private notifyProjectsChanged() {
    this.projects.update((list) => [...list]);
  }

  private replaceProject(projectId: string, updated: Project) {
    const list = this.projects().map((p) => (p.id === projectId ? updated : p));
    this.projects.set(list);
    if (this.currentProject()?.id === projectId) {
      this.currentProject.set(updated);
    }
  }

  private reconcileTask(projectId: string, taskId: number, saved: Task, projectStatus: ProjectStatus | null) {
    const project = this.projects().find((p) => p.id === projectId);
    if (!project) return;
    replaceTaskInProject(project, taskId, saved);
    if (projectStatus && project.status !== projectStatus) {
      project.status = projectStatus;
    }
    this.notifyProjectsChanged();
  }
}

function hasStarted(project: Project): boolean {
  return project.columns.slice(1).some((column) => column.tasks.length > 0);
}

function findTaskInProject(project: Project, taskId: number): Task | null {
  for (const col of project.columns) {
    const found = col.tasks.find((t) => t.id === taskId);
    if (found) return found;
  }
  return project.archivedTasks.find((t) => t.id === taskId) ?? null;
}

function replaceTaskInProject(project: Project, taskId: number, replacement: Task): void {
  for (const col of project.columns) {
    const idx = col.tasks.findIndex((t) => t.id === taskId);
    if (idx !== -1) {
      col.tasks[idx] = replacement;
      return;
    }
  }
  const archivedIdx = project.archivedTasks.findIndex((t) => t.id === taskId);
  if (archivedIdx !== -1) {
    project.archivedTasks[archivedIdx] = replacement;
  }
}

function describeTask(task: Task): string {
  const parts = [`Title: "${task.content}"`];
  if (task.description) parts.push(`Description: ${task.description}`);
  if (task.checklist?.length) {
    const done = task.checklist.filter((i) => i.completed).length;
    parts.push(`Checklist: ${done}/${task.checklist.length} done`);
  }
  if (task.notes) parts.push(`Notes: ${task.notes}`);
  return parts.join('\n');
}

function diffTask(prev: Task, next: Task): TaskPatchPayload {
  const patch: TaskPatchPayload = {};
  const fields: (keyof TaskPatchPayload)[] = [
    'content',
    'description',
    'color',
    'icon',
    'checklistTitle',
    'notes',
    'completedAt',
  ];
  for (const field of fields) {
    if (prev[field] !== next[field]) {
      (patch as Record<string, unknown>)[field] = next[field];
    }
  }
  if (JSON.stringify(prev.checklist) !== JSON.stringify(next.checklist)) {
    patch.checklist = next.checklist;
  }
  return patch;
}
