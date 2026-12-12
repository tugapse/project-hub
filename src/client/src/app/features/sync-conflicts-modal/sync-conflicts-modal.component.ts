import { Component, EventEmitter, Input, Output } from '@angular/core';
import { ShadowSyncConflict } from '../../core/models/sync.model';

@Component({
  selector: 'app-sync-conflicts-modal',
  standalone: true,
  host: {
    '(document:keydown.escape)': 'closed.emit()',
  },
  template: `
    <div class="conflict-overlay" (click)="closed.emit()">
      <div
        class="conflict-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="shadow-conflicts-title"
        (click)="$event.stopPropagation()"
      >
        <div class="modal-header">
          <div>
            <h3 id="shadow-conflicts-title">Shadow Sync Conflicts ({{ conflicts.length }})</h3>
            <p class="lead">
              These items were changed both offline on this Shadow and on the Main server. Choose which version to keep.
            </p>
          </div>
          <button type="button" class="close-btn" (click)="closed.emit()" aria-label="Close">×</button>
        </div>

        @if (conflicts.length === 0) {
          <p class="empty">All conflicts have been resolved.</p>
        } @else {
          <div class="conflict-list">
            @for (item of conflicts; track item.conflict_id) {
              <div class="conflict-card">
                <div class="card-head">
                  <span class="kind-badge">{{ item.entity_kind }}</span>
                  <strong>{{ item.label }}</strong>
                  <span class="action-tag">{{ item.action }}</span>
                </div>

                <div class="comparison">
                  <div class="pane">
                    <div class="pane-title">Main server</div>
                    <pre>{{ formatFields(item.server_fields) }}</pre>
                  </div>
                  <div class="pane">
                    <div class="pane-title">Local shadow</div>
                    <pre>{{ formatFields(item.local_fields) }}</pre>
                  </div>
                </div>

                <div class="actions">
                  <button
                    type="button"
                    class="btn-keep"
                    [disabled]="resolvingId === item.conflict_id"
                    (click)="resolved.emit({ conflictId: item.conflict_id, resolution: 'keep_server' })"
                  >
                    Keep server version
                  </button>
                  <button
                    type="button"
                    class="btn-overwrite"
                    [disabled]="resolvingId === item.conflict_id || item.deleted_on_server"
                    [title]="item.deleted_on_server ? 'Entity was deleted on the Main server' : ''"
                    (click)="resolved.emit({ conflictId: item.conflict_id, resolution: 'keep_local' })"
                  >
                    Keep local version
                  </button>
                </div>
              </div>
            }
          </div>
        }
      </div>
    </div>
  `,
  styles: `
    .conflict-overlay {
      position: fixed;
      inset: 0;
      background: var(--color-backdrop);
      display: flex;
      align-items: center;
      justify-content: center;
      z-index: 1100;
      padding: 20px;
      box-sizing: border-box;
    }
    .conflict-modal {
      background: var(--color-surface-raised);
      color: var(--color-text);
      border: 1px solid var(--color-border);
      border-top: 4px solid var(--color-warning);
      border-radius: 10px;
      box-shadow: 0 16px 40px rgba(0, 0, 0, 0.3);
      width: min(720px, 100%);
      max-height: 85vh;
      display: flex;
      flex-direction: column;
      padding: 20px 24px;
      box-sizing: border-box;
    }
    .modal-header {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 12px;
      margin-bottom: 14px;
    }
    h3 {
      margin: 0 0 6px;
      font-size: 1.1rem;
    }
    .lead {
      margin: 0;
      font-size: 0.88rem;
      color: var(--color-text-muted);
      line-height: 1.45;
    }
    .close-btn {
      background: transparent;
      border: none;
      color: var(--color-text-muted);
      font-size: 1.4rem;
      line-height: 1;
      cursor: pointer;
      padding: 4px 8px;
    }
    .conflict-list {
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .conflict-card {
      border: 1px solid var(--color-border);
      border-radius: 8px;
      background: var(--color-surface);
      padding: 14px;
    }
    .card-head {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 10px;
      font-size: 0.92rem;
    }
    .kind-badge {
      text-transform: uppercase;
      font-size: 0.7rem;
      font-weight: 700;
      padding: 2px 7px;
      border-radius: 4px;
      background: var(--color-surface-sunken);
      color: var(--color-text-muted);
    }
    .action-tag {
      font-size: 0.78rem;
      color: var(--color-text-muted);
    }
    .comparison {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
      margin-bottom: 12px;
    }
    .pane {
      border: 1px solid var(--color-border);
      border-radius: 6px;
      background: var(--color-surface-raised);
      padding: 8px 10px;
      min-width: 0;
    }
    .pane-title {
      font-size: 0.72rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.4px;
      color: var(--color-text-muted);
      margin-bottom: 4px;
    }
    pre {
      margin: 0;
      font-family: inherit;
      font-size: 0.82rem;
      white-space: pre-wrap;
      word-break: break-word;
    }
    .actions {
      display: flex;
      justify-content: flex-end;
      gap: 10px;
    }
    button:not(.close-btn) {
      padding: 7px 14px;
      border-radius: 6px;
      cursor: pointer;
      font-weight: 600;
      font-size: 0.84rem;
    }
    button:disabled {
      opacity: 0.5;
      cursor: not-allowed;
    }
    .btn-keep {
      background: var(--color-accent);
      color: var(--color-on-accent);
      border: none;
    }
    .btn-overwrite {
      background: transparent;
      color: var(--color-danger);
      border: 1px solid var(--color-danger);
    }
    .empty {
      color: var(--color-text-muted);
      font-size: 0.9rem;
    }
    @media (max-width: 600px) {
      .comparison {
        grid-template-columns: 1fr;
      }
      .actions {
        flex-direction: column-reverse;
      }
    }
  `,
})
export class SyncConflictsModalComponent {
  @Input() conflicts: ShadowSyncConflict[] = [];
  @Input() resolvingId: string | null = null;
  @Output() resolved = new EventEmitter<{ conflictId: string; resolution: 'keep_local' | 'keep_server' }>();
  @Output() closed = new EventEmitter<void>();

  formatFields(fields: Record<string, unknown>): string {
    const entries = Object.entries(fields ?? {});
    if (entries.length === 0) return '(no changes)';
    return entries
      .map(([k, v]) => {
        const rendered = typeof v === 'string' ? v : JSON.stringify(v, null, 2);
        return `${k}: ${rendered}`;
      })
      .join('\n');
  }
}
