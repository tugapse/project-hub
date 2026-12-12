import { Component, OnInit, effect, inject, signal, untracked } from '@angular/core';

import { Project, Task } from './core/models';
import { isInDoneColumn } from './core/state/done-tasks';
import { AuthService } from './core/services/auth.service';
import { ThemeService } from './core/services/theme.service';
import { ProjectStore } from './core/state/project.store';
import { SettingsStore } from './core/state/settings.store';
import { SyncStore } from './core/state/sync.store';
import { DeviceApproveComponent } from './features/device-approve/device-approve.component';
import { HistoryModalComponent } from './features/history-modal/history-modal.component';
import { LoginComponent } from './features/login/login.component';
import { MainViewComponent } from './features/main-view/main-view.component';
import { SettingsModalComponent } from './features/settings-modal/settings-modal.component';
import { SidebarComponent } from './features/sidebar/sidebar.component';
import { SyncConflictsModalComponent } from './features/sync-conflicts-modal/sync-conflicts-modal.component';
import { TaskModalComponent } from './features/task-modal/task-modal.component';
import { ConfirmDialogComponent } from './shared/confirm-dialog/confirm-dialog.component';
import { ConflictModalComponent } from './shared/conflict-modal/conflict-modal.component';

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [
    TaskModalComponent,
    SidebarComponent,
    MainViewComponent,
    LoginComponent,
    DeviceApproveComponent,
    ConfirmDialogComponent,
    ConflictModalComponent,
    SettingsModalComponent,
    HistoryModalComponent,
    SyncConflictsModalComponent,
  ],
  templateUrl: './app.html',
  styleUrls: ['./app.css'],
})
export class AppComponent implements OnInit {
  readonly auth = inject(AuthService);
  readonly store = inject(ProjectStore);
  readonly theme = inject(ThemeService);
  readonly settings = inject(SettingsStore);
  readonly shadowSync = inject(SyncStore);

  /** Set when the page was opened from a device-flow link (`?user_code=XXXX-XXXX`). */
  readonly deviceUserCode = signal<string | null>(new URLSearchParams(location.search).get('user_code'));

  readonly isSidebarCollapsed = signal(typeof window !== 'undefined' && window.innerWidth <= 768);
  /** Copy of the task being edited in the modal; null when the modal is closed. */
  readonly editingTask = signal<Task | null>(null);
  readonly showSettings = signal(false);
  readonly showHistory = signal(false);
  readonly showShadowConflicts = signal(false);

  constructor() {
    // (Re)load the settings and projects every time the user becomes authenticated.
    effect(() => {
      if (this.auth.status() === 'authenticated') {
        untracked(() => {
          this.settings.load();
          this.store.load();
          this.shadowSync.load();
        });
      }
    });
  }

  ngOnInit() {
    this.theme.init();
    this.auth.check();
  }

  /** Leaves the device approval screen and drops the code from the URL. */
  closeDeviceApproval() {
    this.deviceUserCode.set(null);
    const url = new URL(location.href);
    url.searchParams.delete('user_code');
    history.replaceState(history.state, '', url);
  }

  openTask(task: Task) {
    this.editingTask.set({ ...task, checklist: task.checklist.map((i) => ({ ...i })) });
  }

  saveTask(task: Task) {
    this.store.updateTask(task);
    this.closeTask();
  }

  /** True if the task in the modal can be archived (it is done and still on the board). */
  canArchiveEditingTask(): boolean {
    const project = this.store.currentProject();
    const task = this.editingTask();
    return !!project && !!task && isInDoneColumn(project, task.id);
  }

  editingTaskColumnId(): string | null {
    const project = this.store.currentProject();
    const task = this.editingTask();
    if (!project || !task) return null;
    return project.columns.find((c) => c.tasks.some((t) => t.id === task.id))?.id ?? null;
  }

  moveEditingTaskToColumn(targetColumnId: string) {
    const project = this.store.currentProject();
    const task = this.editingTask();
    if (!project || !task) return;
    this.store.updateTask(task);
    const liveTask = project.columns.flatMap((c) => c.tasks).find((t) => t.id === task.id) ?? task;
    this.store.moveTask(project, liveTask, targetColumnId, null);
    this.closeTask();
  }

  selectProject(project: Project) {
    this.store.select(project);
    if (typeof window !== 'undefined' && window.innerWidth <= 768) {
      this.isSidebarCollapsed.set(true);
    }
  }

  archiveTask(task: Task) {
    const project = this.store.currentProject();
    this.store.updateTask(task);
    if (project) this.store.archiveTasks(project, [task]);
    this.closeTask();
  }

  closeTask() {
    this.editingTask.set(null);
  }

  toggleSidebar() {
    this.isSidebarCollapsed.update((v) => !v);
  }

  openShadowConflicts() {
    this.shadowSync.loadConflicts();
    this.showShadowConflicts.set(true);
  }

  resolveShadowConflict(event: { conflictId: string; resolution: 'keep_local' | 'keep_server' }) {
    this.shadowSync.resolveConflict(event.conflictId, event.resolution, () => {
      this.store.refresh();
      if (this.shadowSync.state().conflict_count === 0) {
        this.showShadowConflicts.set(false);
      }
    });
  }
}
