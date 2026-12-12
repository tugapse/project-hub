import { Component, EventEmitter, Input, Output } from '@angular/core';
import { HeaderComponent } from '../header/header.component';
import { BoardComponent, TaskMoveEvent } from '../board/board.component';
import { Column, Project, ProjectStatus, ShadowSyncState, SyncState, Task } from '../../core/models';

@Component({
  selector: 'app-main-view',
  standalone: true,
  imports: [HeaderComponent, BoardComponent],
  templateUrl: './main-view.component.html',
  styleUrls: ['./main-view.component.css'],
})
export class MainViewComponent {
  @Input() currentProject: Project | null = null;
  @Input() syncState: SyncState = 'synced';
  @Input() shadowSync: ShadowSyncState | null = null;
  @Input() isDarkMode = false;

  @Output() taskAdded = new EventEmitter<{ column: Column; content: string }>();
  @Output() taskMoved = new EventEmitter<TaskMoveEvent>();
  @Output() statusChanged = new EventEmitter<ProjectStatus>();
  @Output() taskOpened = new EventEmitter<Task>();
  @Output() taskDeleted = new EventEmitter<{ column: Column; task: Task }>();
  @Output() themeToggled = new EventEmitter<void>();
  @Output() historyOpened = new EventEmitter<void>();
  @Output() settingsOpened = new EventEmitter<void>();
  @Output() shadowSyncTriggered = new EventEmitter<void>();
  @Output() shadowConflictsOpened = new EventEmitter<void>();
  @Output() taskRestored = new EventEmitter<Task>();
  @Output() tasksArchived = new EventEmitter<Task[]>();
}
