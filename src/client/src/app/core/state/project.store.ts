import { DestroyRef, Injectable, effect, inject, signal, untracked } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Subject, catchError, concatMap, debounceTime, map, of } from 'rxjs';

import { Column, Project, ProjectStatus, SyncState, Task } from '../models';
import { ApiService } from '../services/api.service';
import { AuthService } from '../services/auth.service';
import { archiveDoneTasksNow, restoreArchivedTask, updateDoneTasks } from './done-tasks';
import { SettingsStore } from './settings.store';

/** Prefix of the localStorage key that remembers each user's last opened project. */
const LAST_PROJECT_KEY = 'last-project-id';
const SAVE_DEBOUNCE_MS = 300;
/** How often open tabs look for done tasks to archive. */
const ARCHIVE_CHECK_MS = 60 * 60 * 1000;

/**
 * Single source of truth for projects and their sync state.
 *
 * Components still mutate project objects in place (drag & drop, inline edits)
 * and then call `save()`. Saves are debounced and sent one at a time, in order,
 * so rapid changes never race each other on the server.
 */
@Injectable({ providedIn: 'root' })
export class ProjectStore {
  private api = inject(ApiService);
  private auth = inject(AuthService);
  private settings = inject(SettingsStore);

  readonly projects = signal<Project[]>([]);
  readonly currentProject = signal<Project | null>(null);
  readonly syncState = signal<SyncState>('synced');
  /** True once the signed-in user's projects arrived from the server. */
  private readonly loaded = signal(false);

  private saveRequests = new Subject<number>();
  private saveVersion = 0;

  constructor() {
    const destroyRef = inject(DestroyRef);

    // Archive once both projects and settings are in, and again whenever the setting changes.
    effect(() => {
      if (this.loaded() && this.settings.loaded()) {
        this.settings.settings().archiveDoneAfterDays;
        untracked(() => this.archiveDoneTasks());
      }
    });
    const timer = setInterval(() => this.archiveDoneTasks(), ARCHIVE_CHECK_MS);
    destroyRef.onDestroy(() => clearInterval(timer));

    this.saveRequests
      .pipe(
        debounceTime(SAVE_DEBOUNCE_MS),
        concatMap((version) =>
          this.api.saveProjects(this.projects()).pipe(
            map(() => ({ version, ok: true })),
            catchError(() => of({ version, ok: false })),
          ),
        ),
        takeUntilDestroyed(destroyRef),
      )
      .subscribe(({ version, ok }) => {
        if (!ok) {
          this.syncState.set('error');
        } else if (version === this.saveVersion) {
          this.syncState.set('synced');
        }
      });
  }

  private get lastProjectKey(): string {
    return `${LAST_PROJECT_KEY}:${this.auth.username() ?? ''}`;
  }

  load() {
    // Drop whatever a previously signed-in user had open.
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

  save() {
    this.syncState.set('syncing');
    this.saveRequests.next(++this.saveVersion);
  }

  // --- Projects ---

  select(project: Project) {
    this.currentProject.set(project);
    if (project.status !== ProjectStatus.ARCHIVED) {
      localStorage.setItem(this.lastProjectKey, project.id);
    }
  }

  add(name: string) {
    name = name.trim();
    if (!name) return;
    const project: Project = {
      id: Date.now().toString(),
      name,
      columns: [
        { id: 'todo', title: 'To Do', tasks: [] },
        { id: 'doing', title: 'Doing', tasks: [] },
        { id: 'done', title: 'Done', tasks: [] },
      ],
      status: ProjectStatus.NOT_STARTED,
      archivedTasks: [],
    };
    this.projects.update((list) => [...list, project]);
    this.select(project);
    this.save();
  }

  setStatus(project: Project, status: ProjectStatus) {
    if (project.status === status) return;
    project.status = status;
    this.projects.update((list) => [...list]);
    this.save();
  }

  /**
   * Call after tasks are added or moved on the board. A not-started project
   * becomes active as soon as any task leaves the first column.
   */
  boardChanged() {
    const project = this.currentProject();
    if (project) {
      // Stamp or clear completion times only; archiving waits for the periodic check.
      updateDoneTasks([project], 0, new Date());
    }
    if (project?.status === ProjectStatus.NOT_STARTED && hasStarted(project)) {
      project.status = ProjectStatus.ACTIVE;
      this.projects.update((list) => [...list]);
    }
    this.save();
  }

  /** Moves stale done tasks of every project to its archive, per the user's settings. */
  archiveDoneTasks() {
    if (!this.loaded() || !this.settings.loaded()) return;
    const days = this.settings.settings().archiveDoneAfterDays;
    if (updateDoneTasks(this.projects(), days, new Date())) {
      this.projects.update((list) => [...list]);
      this.save();
    }
  }

  /** Archives done tasks now, without waiting for the archive period. */
  archiveTasks(project: Project, tasks: Task[]) {
    if (archiveDoneTasksNow(project, tasks.map((t) => t.id), new Date())) {
      this.projects.update((list) => [...list]);
      this.save();
    }
  }

  restoreTask(project: Project, task: Task) {
    if (restoreArchivedTask(project, task.id, new Date())) {
      this.projects.update((list) => [...list]);
      this.save();
    }
  }

  delete(project: Project) {
    const remaining = this.projects().filter((p) => p.id !== project.id);
    this.projects.set(remaining);
    if (this.currentProject()?.id === project.id) {
      this.currentProject.set(remaining[0] ?? null);
    }
    this.save();
  }

  // --- Tasks ---

  updateTask(updated: Task) {
    const project = this.currentProject();
    if (!project) return;
    for (const tasks of [...project.columns.map((c) => c.tasks), project.archivedTasks]) {
      const index = tasks.findIndex((t) => t.id === updated.id);
      if (index !== -1) {
        tasks[index] = updated;
        break;
      }
    }
    this.save();
  }

  deleteTask(column: Column, task: Task) {
    const index = column.tasks.findIndex((t) => t.id === task.id);
    if (index !== -1) {
      column.tasks.splice(index, 1);
      this.save();
    }
  }
}

function hasStarted(project: Project): boolean {
  return project.columns.slice(1).some((column) => column.tasks.length > 0);
}
