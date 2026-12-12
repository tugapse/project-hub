import { DatePipe } from '@angular/common';
import { Component, EventEmitter, OnInit, Output, inject, signal } from '@angular/core';
import { HistoryEntry, Project, SnapshotSummary } from '../../core/models';
import { ApiService } from '../../core/services/api.service';
import { ConfirmService } from '../../core/services/confirm.service';

type HistoryTab = 'activity' | 'snapshots';

@Component({
  selector: 'app-history-modal',
  standalone: true,
  imports: [DatePipe],
  host: {
    '(document:keydown.escape)': 'closed.emit()',
  },
  template: `
    <div class="history-overlay" (click)="closed.emit()">
      <div
        class="history-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="history-title"
        (click)="$event.stopPropagation()"
      >
        <div class="modal-header">
          <h3 id="history-title">History</h3>
          <div class="tabs">
            <button
              type="button"
              class="tab-btn"
              [class.active]="tab() === 'activity'"
              (click)="tab.set('activity')"
            >
              Activity ({{ operations().length }})
            </button>
            <button
              type="button"
              class="tab-btn"
              [class.active]="tab() === 'snapshots'"
              (click)="tab.set('snapshots')"
            >
              Snapshots ({{ snapshots().length }})
            </button>
          </div>
          <button type="button" class="close-btn" (click)="closed.emit()" aria-label="Close">&times;</button>
        </div>

        @if (error()) {
          <div class="error-banner">{{ error() }}</div>
        }

        <div class="modal-body">
          @if (loading()) {
            <div class="empty-state">Loading history...</div>
          } @else if (tab() === 'activity') {
            @if (operations().length === 0) {
              <div class="empty-state">No recorded operations yet.</div>
            } @else {
              @for (op of operations(); track op.id) {
                <div class="row" [class.undone]="op.undone">
                  <div class="row-main">
                    <div class="row-summary">
                      <span class="author">{{ op.author.label }}</span>
                      <span>{{ op.summary }}</span>
                    </div>
                    <div class="row-meta">
                      <span>{{ op.timestamp | date: 'medium' }}</span>
                      @if (op.project_name) {
                        <span>· {{ op.project_name }}</span>
                      }
                      @if (op.undone) {
                        <span class="badge-undone">Undone</span>
                      }
                    </div>
                  </div>
                  <button
                    type="button"
                    class="action-btn"
                    [disabled]="busy() || op.undone"
                    (click)="undo(op)"
                  >
                    Undo
                  </button>
                </div>
              }
            }
          } @else {
            @if (snapshots().length === 0) {
              <div class="empty-state">No daily snapshots yet.</div>
            } @else {
              @for (snap of snapshots(); track snap.id) {
                <div class="row">
                  <div class="row-main">
                    <div class="row-summary">
                      <strong>{{ snap.date }}</strong>
                      <span>— {{ snap.project_count }} project(s), {{ snap.task_count }} task(s)</span>
                    </div>
                    <div class="row-meta">Saved {{ snap.timestamp | date: 'medium' }}</div>
                  </div>
                  <button
                    type="button"
                    class="action-btn"
                    [disabled]="busy()"
                    (click)="restore(snap)"
                  >
                    Restore
                  </button>
                </div>
              }
            }
          }
        </div>
      </div>
    </div>
  `,
  styles: `
    .history-overlay {
      position: fixed;
      inset: 0;
      background: var(--color-backdrop);
      display: flex;
      align-items: center;
      justify-content: center;
      z-index: 1050;
      padding: 20px;
      box-sizing: border-box;
    }
    .history-modal {
      background: var(--color-surface-raised);
      color: var(--color-text);
      border: 1px solid var(--color-border);
      border-radius: 10px;
      box-shadow: 0 16px 40px rgba(0, 0, 0, 0.25);
      width: min(680px, 100%);
      max-height: 80vh;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }
    .modal-header {
      display: flex;
      align-items: center;
      gap: 16px;
      padding: 16px 20px;
      border-bottom: 1px solid var(--color-border);
    }
    h3 {
      margin: 0;
      font-size: 1.1rem;
    }
    .tabs {
      display: flex;
      gap: 6px;
      margin-right: auto;
    }
    .tab-btn {
      background: transparent;
      border: 1px solid var(--color-border);
      color: var(--color-text-muted);
      padding: 6px 12px;
      border-radius: 6px;
      cursor: pointer;
      font-size: 0.85rem;
      font-weight: 600;
    }
    .tab-btn.active {
      background: var(--color-accent-soft);
      border-color: var(--color-accent);
      color: var(--color-accent);
    }
    .close-btn {
      background: transparent;
      border: none;
      color: var(--color-text-muted);
      font-size: 24px;
      line-height: 1;
      cursor: pointer;
      padding: 0 4px;
    }
    .error-banner {
      background: rgba(235, 90, 70, 0.14);
      color: var(--color-danger);
      padding: 10px 20px;
      font-size: 0.85rem;
      border-bottom: 1px solid var(--color-border);
    }
    .modal-body {
      overflow-y: auto;
      padding: 12px 20px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .empty-state {
      text-align: center;
      color: var(--color-text-muted);
      padding: 32px 12px;
      font-size: 0.9rem;
    }
    .row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 10px 12px;
      border: 1px solid var(--color-border);
      border-radius: 8px;
      background: var(--color-surface);
    }
    .row.undone {
      opacity: 0.6;
    }
    .row-main {
      display: flex;
      flex-direction: column;
      gap: 4px;
      min-width: 0;
    }
    .row-summary {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      font-size: 0.9rem;
    }
    .author {
      font-weight: 700;
      color: var(--color-accent);
    }
    .row-meta {
      display: flex;
      gap: 6px;
      font-size: 0.78rem;
      color: var(--color-text-muted);
    }
    .badge-undone {
      color: var(--color-warning);
      font-weight: 600;
    }
    .action-btn {
      background: transparent;
      border: 1px solid var(--color-border);
      color: var(--color-text);
      padding: 6px 12px;
      border-radius: 6px;
      cursor: pointer;
      font-size: 0.82rem;
      font-weight: 600;
      flex-shrink: 0;
    }
    .action-btn:hover:not(:disabled) {
      border-color: var(--color-accent);
      color: var(--color-accent);
    }
    .action-btn:disabled {
      opacity: 0.4;
      cursor: default;
    }
  `,
})
export class HistoryModalComponent implements OnInit {
  private readonly api = inject(ApiService);
  private readonly confirm = inject(ConfirmService);

  @Output() closed = new EventEmitter<void>();
  @Output() projectsRestored = new EventEmitter<Project[]>();

  readonly tab = signal<HistoryTab>('activity');
  readonly loading = signal(true);
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);
  readonly operations = signal<HistoryEntry[]>([]);
  readonly snapshots = signal<SnapshotSummary[]>([]);

  ngOnInit() {
    this.reload();
  }

  reload() {
    this.loading.set(true);
    this.error.set(null);
    this.api.fetchHistory(100).subscribe({
      next: (res) => {
        this.operations.set(res.operations);
        this.snapshots.set(res.snapshots);
        this.loading.set(false);
      },
      error: () => {
        this.error.set('Failed to load history.');
        this.loading.set(false);
      },
    });
  }

  undo(op: HistoryEntry) {
    this.busy.set(true);
    this.error.set(null);
    this.api.undoHistoryOperation(op.id).subscribe({
      next: (res) => {
        this.busy.set(false);
        this.projectsRestored.emit(res.projects);
        this.reload();
      },
      error: (err) => {
        this.busy.set(false);
        this.error.set(err?.error?.detail || 'Failed to undo operation.');
      },
    });
  }

  async restore(snap: SnapshotSummary) {
    const ok = await this.confirm.confirm({
      title: 'Restore snapshot',
      message: `Restore all boards to the ${snap.date} snapshot? The current state will be recorded in history so you can undo this.`,
      confirmText: 'Restore',
      danger: false,
    });
    if (!ok) return;

    this.busy.set(true);
    this.error.set(null);
    this.api.restoreHistorySnapshot(snap.id).subscribe({
      next: (res) => {
        this.busy.set(false);
        this.projectsRestored.emit(res.projects);
        this.reload();
      },
      error: (err) => {
        this.busy.set(false);
        this.error.set(err?.error?.detail || 'Failed to restore snapshot.');
      },
    });
  }
}
