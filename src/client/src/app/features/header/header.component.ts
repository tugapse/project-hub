import { Component, Input, Output, EventEmitter, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { AuthService } from '../../core/services/auth.service';
import { PROJECT_STATUS_LABELS, Project, ProjectStatus, ShadowSyncState, SyncState } from '../../core/models';
import { ProjectStatusIconComponent } from '../../shared/project-status-icon/project-status-icon.component';

@Component({
  selector: 'app-header',
  standalone: true,
  imports: [CommonModule, ProjectStatusIconComponent],
  templateUrl: './header.component.html',
  styleUrls: ['./header.component.css'],
})
export class HeaderComponent {
  readonly auth = inject(AuthService);

  @Input() currentProject: Project | null = null;
  @Input() syncState: SyncState | null = null;
  @Input() shadowSync: ShadowSyncState | null = null;
  @Input() isDarkMode = false;
  @Output() themeToggled = new EventEmitter<void>();
  @Output() historyOpened = new EventEmitter<void>();
  @Output() settingsOpened = new EventEmitter<void>();
  @Output() statusChanged = new EventEmitter<ProjectStatus>();
  @Output() shadowSyncTriggered = new EventEmitter<void>();
  @Output() shadowConflictsOpened = new EventEmitter<void>();

  readonly statuses = [ProjectStatus.NOT_STARTED, ProjectStatus.ACTIVE, ProjectStatus.ARCHIVED];
  readonly statusLabels = PROJECT_STATUS_LABELS;

  onToggleTheme() {
    this.themeToggled.emit();
  }

  shadowTooltip(): string {
    if (!this.shadowSync?.linked) return '';
    const parts = [`Shadow of ${this.shadowSync.remote_url}`];
    if (this.shadowSync.last_synced_at) {
      parts.push(`Last synced: ${new Date(this.shadowSync.last_synced_at).toLocaleString()}`);
    }
    if (this.shadowSync.last_error) {
      parts.push(`Error: ${this.shadowSync.last_error}`);
    }
    parts.push('Click to sync now');
    return parts.join('\n');
  }
}
