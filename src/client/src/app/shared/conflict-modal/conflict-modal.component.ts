import { Component, Input } from '@angular/core';
import { SyncConflict } from '../../core/state/project.store';

@Component({
  selector: 'app-conflict-modal',
  standalone: true,
  host: {
    '(document:keydown.escape)': 'conflict.keepServer()',
  },
  template: `
    <div class="conflict-overlay" (click)="conflict.keepServer()">
      <div
        class="conflict-modal"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="conflict-title"
        (click)="$event.stopPropagation()"
      >
        <h3 id="conflict-title">Update conflict</h3>
        <p class="lead">
          Someone else modified <strong>{{ conflict.label }}</strong> while you tried to {{ conflict.action }}.
          Choose which version to keep:
        </p>

        <div class="comparison">
          <div class="pane">
            <div class="pane-title">Current server version</div>
            <pre>{{ conflict.serverSummary }}</pre>
          </div>
          <div class="pane">
            <div class="pane-title">Your change</div>
            <pre>{{ conflict.localSummary }}</pre>
          </div>
        </div>

        <div class="actions">
          <button type="button" class="btn-keep" (click)="conflict.keepServer()">Keep server version</button>
          <button type="button" class="btn-overwrite" (click)="conflict.retryForce()">Overwrite with mine</button>
        </div>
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
      width: min(620px, 100%);
      padding: 20px 24px;
      box-sizing: border-box;
    }
    h3 {
      margin: 0 0 10px;
      font-size: 1.1rem;
    }
    .lead {
      margin: 0 0 16px;
      font-size: 0.9rem;
      color: var(--color-text-muted);
      line-height: 1.45;
    }
    .comparison {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 12px;
      margin-bottom: 18px;
    }
    .pane {
      border: 1px solid var(--color-border);
      border-radius: 8px;
      background: var(--color-surface);
      padding: 10px 12px;
      min-width: 0;
    }
    .pane-title {
      font-size: 0.78rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.5px;
      color: var(--color-text-muted);
      margin-bottom: 6px;
    }
    pre {
      margin: 0;
      font-family: inherit;
      font-size: 0.85rem;
      white-space: pre-wrap;
      word-break: break-word;
    }
    .actions {
      display: flex;
      justify-content: flex-end;
      gap: 10px;
    }
    button {
      padding: 8px 16px;
      border-radius: 6px;
      cursor: pointer;
      font-weight: 600;
      font-size: 0.88rem;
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
export class ConflictModalComponent {
  @Input({ required: true }) conflict!: SyncConflict;
}
