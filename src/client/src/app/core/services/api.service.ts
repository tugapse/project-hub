import { HttpClient, HttpResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable, map } from 'rxjs';
import {
  Column,
  HistoryListResponse,
  HistoryRestoreResponse,
  Project,
  ProjectStatus,
  ShadowSyncConflict,
  ShadowSyncState,
  Task,
  UserSettings,
} from '../models';

export interface ProjectCreatePayload {
  id?: string;
  name: string;
  status?: ProjectStatus;
  columns?: Column[];
}

export interface ProjectPatchPayload {
  name?: string;
  status?: ProjectStatus;
}

export interface ProjectMovePayload {
  before: string | null;
  status?: ProjectStatus;
}

export interface TaskCreatePayload {
  id?: number;
  content: string;
  description?: string;
  color?: string;
  icon?: string;
  checklistTitle?: string;
  checklist?: Task['checklist'];
  notes?: string;
  completedAt?: string | null;
}

export type TaskPatchPayload = Partial<Omit<Task, 'id'>>;

export interface TaskMoveResult {
  task: Task;
  projectStatus: ProjectStatus | null;
}

@Injectable({ providedIn: 'root' })
export class ApiService {
  private http = inject(HttpClient);

  // Relative to the document <base href>, so it works at "/" and behind a sub-path like "/hub/".
  // In dev, `ng serve` proxies /api to the Python server (see proxy.conf.json).
  private readonly API_URL = 'api/projects';
  private readonly SETTINGS_URL = 'api/settings';
  private readonly HISTORY_URL = 'api/history';
  private readonly SYNC_URL = 'api/sync';

  // --- Projects ---

  fetchProjects(): Observable<Project[]> {
    return this.http
      .get<Project[]>(this.API_URL)
      .pipe(map((projects) => projects.map((p) => this.normalizeProject(p))));
  }

  fetchProject(projectId: string): Observable<Project> {
    return this.http
      .get<Project>(`${this.API_URL}/${encodeURIComponent(projectId)}`)
      .pipe(map((p) => this.normalizeProject(p)));
  }

  createProject(payload: ProjectCreatePayload): Observable<Project> {
    return this.http
      .post<Project>(this.API_URL, payload)
      .pipe(map((p) => this.normalizeProject(p)));
  }

  updateProject(projectId: string, patch: ProjectPatchPayload, revision?: number): Observable<Project> {
    return this.http
      .patch<Project>(`${this.API_URL}/${encodeURIComponent(projectId)}`, patch, {
        headers: this.ifMatchHeaders(revision),
      })
      .pipe(map((p) => this.normalizeProject(p)));
  }

  deleteProject(projectId: string, revision?: number): Observable<void> {
    return this.http.delete<void>(`${this.API_URL}/${encodeURIComponent(projectId)}`, {
      headers: this.ifMatchHeaders(revision),
    });
  }

  moveProject(projectId: string, payload: ProjectMovePayload, revision?: number): Observable<Project> {
    return this.http
      .post<Project>(`${this.API_URL}/${encodeURIComponent(projectId)}/move`, payload, {
        headers: this.ifMatchHeaders(revision),
      })
      .pipe(map((p) => this.normalizeProject(p)));
  }

  // --- Tasks ---

  createTask(projectId: string, columnId: string, payload: TaskCreatePayload): Observable<TaskMoveResult> {
    return this.http
      .post<Task>(
        `${this.API_URL}/${encodeURIComponent(projectId)}/columns/${encodeURIComponent(columnId)}/tasks`,
        payload,
        { observe: 'response' },
      )
      .pipe(map((res) => this.toTaskMoveResult(res)));
  }

  updateTask(projectId: string, taskId: number, patch: TaskPatchPayload, revision?: number): Observable<Task> {
    return this.http
      .patch<Task>(`${this.API_URL}/${encodeURIComponent(projectId)}/tasks/${taskId}`, patch, {
        headers: this.ifMatchHeaders(revision),
      })
      .pipe(map((t) => this.normalizeTask(t)));
  }

  deleteTask(projectId: string, taskId: number, revision?: number): Observable<void> {
    return this.http.delete<void>(`${this.API_URL}/${encodeURIComponent(projectId)}/tasks/${taskId}`, {
      headers: this.ifMatchHeaders(revision),
    });
  }

  moveTask(
    projectId: string,
    taskId: number,
    column: string,
    before: number | null,
    revision?: number,
  ): Observable<TaskMoveResult> {
    return this.http
      .post<Task>(
        `${this.API_URL}/${encodeURIComponent(projectId)}/tasks/${taskId}/move`,
        { column, before },
        { observe: 'response', headers: this.ifMatchHeaders(revision) },
      )
      .pipe(map((res) => this.toTaskMoveResult(res)));
  }

  archiveTasks(
    projectId: string,
    body: { task_ids?: number[]; older_than_days?: number },
  ): Observable<Project> {
    return this.http
      .post<Project>(`${this.API_URL}/${encodeURIComponent(projectId)}/tasks/archive`, body)
      .pipe(map((p) => this.normalizeProject(p)));
  }

  restoreTask(projectId: string, taskId: number): Observable<Task> {
    return this.http
      .post<Task>(`${this.API_URL}/${encodeURIComponent(projectId)}/tasks/${taskId}/restore`, {})
      .pipe(map((t) => this.normalizeTask(t)));
  }

  // --- History ---

  fetchHistory(limit = 50, projectId?: string): Observable<HistoryListResponse> {
    const params: string[] = [`limit=${limit}`];
    if (projectId) params.push(`project_id=${encodeURIComponent(projectId)}`);
    return this.http.get<HistoryListResponse>(`${this.HISTORY_URL}?${params.join('&')}`);
  }

  undoHistoryOperation(opId: string): Observable<HistoryRestoreResponse> {
    return this.http
      .post<HistoryRestoreResponse>(`${this.HISTORY_URL}/operations/${encodeURIComponent(opId)}/undo`, {})
      .pipe(
        map((res) => ({
          ...res,
          projects: res.projects.map((p) => this.normalizeProject(p)),
        })),
      );
  }

  restoreHistorySnapshot(snapshotId: string): Observable<HistoryRestoreResponse> {
    return this.http
      .post<HistoryRestoreResponse>(
        `${this.HISTORY_URL}/snapshots/${encodeURIComponent(snapshotId)}/restore`,
        {},
      )
      .pipe(
        map((res) => ({
          ...res,
          projects: res.projects.map((p) => this.normalizeProject(p)),
        })),
      );
  }

  // --- Settings ---

  fetchSettings() {
    return this.http.get<UserSettings>(this.SETTINGS_URL);
  }

  saveSettings(settings: UserSettings) {
    return this.http.put<UserSettings>(this.SETTINGS_URL, settings);
  }

  // --- Shadow Sync ---

  getShadowSyncStatus(): Observable<ShadowSyncState> {
    return this.http.get<ShadowSyncState>(`${this.SYNC_URL}/status`);
  }

  triggerShadowSync(): Observable<ShadowSyncState> {
    return this.http.post<ShadowSyncState>(`${this.SYNC_URL}/now`, {});
  }

  getShadowSyncConflicts(): Observable<ShadowSyncConflict[]> {
    return this.http.get<ShadowSyncConflict[]>(`${this.SYNC_URL}/conflicts`);
  }

  resolveShadowSyncConflict(
    conflictId: string,
    resolution: 'keep_local' | 'keep_server',
  ): Observable<ShadowSyncState> {
    return this.http.post<ShadowSyncState>(
      `${this.SYNC_URL}/conflicts/${encodeURIComponent(conflictId)}/resolve`,
      { resolution },
    );
  }

  // --- Helpers ---

  private ifMatchHeaders(revision?: number): Record<string, string> {
    return revision !== undefined ? { 'If-Match': `"${revision}"` } : {};
  }

  private toTaskMoveResult(res: HttpResponse<Task>): TaskMoveResult {
    const statusHeader = res.headers.get('X-Project-Status') as ProjectStatus | null;
    return {
      task: this.normalizeTask(res.body!),
      projectStatus: statusHeader,
    };
  }

  private normalizeProject(project: Project): Project {
    return {
      ...project,
      columns: project.columns.map((column) => ({
        ...column,
        tasks: column.tasks.map((task) => this.normalizeTask(task)),
      })),
      archivedTasks: (project.archivedTasks ?? []).map((task) => this.normalizeTask(task)),
    };
  }

  private normalizeTask(task: Task): Task {
    return {
      ...task,
      checklistTitle: task.checklistTitle || 'Todo :',
      checklist: task.checklist || [],
    };
  }
}
