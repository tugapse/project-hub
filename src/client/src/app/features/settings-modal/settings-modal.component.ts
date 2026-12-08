import { Component, EventEmitter, Input, OnInit, Output } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ThemeId, UserSettings } from '../../core/models';

/** Edits a copy of the user's settings; emits `saved` with the new values. */
@Component({
  selector: 'app-settings-modal',
  standalone: true,
  imports: [FormsModule],
  host: {
    '(document:keydown.escape)': 'closed.emit()',
  },
  template: `
    <div class="settings-overlay" (click)="closed.emit()">
      <form
        class="settings-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-title"
        (click)="$event.stopPropagation()"
        (ngSubmit)="save()"
      >
        <h3 id="settings-title">Settings</h3>

        <label class="field">
          <span>Archive done tasks after (days)</span>
          <input type="number" name="archiveDoneAfterDays" min="0" max="3650" step="1" required
                 [(ngModel)]="draft.archiveDoneAfterDays" />
          <small>Done tasks older than this leave the board and can be restored from the Done column. 0 = never.</small>
        </label>

        <label class="field">
          <span>Theme</span>
          <select name="theme" [(ngModel)]="draft.theme">
            @for (option of themes; track option.id) {
              <option [value]="option.id">{{ option.label }}</option>
            }
          </select>
        </label>

        <div class="actions">
          <button type="button" class="btn-cancel" (click)="closed.emit()">Cancel</button>
          <button type="submit" class="btn-confirm" [disabled]="!isValid()">Save</button>
        </div>
      </form>
    </div>
  `,
  styles: `
    .settings-overlay {
      position: fixed;
      inset: 0;
      background: var(--color-backdrop);
      display: flex;
      align-items: center;
      justify-content: center;
      z-index: 1050;
    }
    .settings-modal {
      background: var(--color-surface-raised);
      color: var(--color-text);
      border: 1px solid var(--color-border);
      border-radius: 8px;
      box-shadow: 0 10px 30px rgba(0, 0, 0, 0.2);
      width: 440px;
      max-width: calc(100vw - 32px);
      padding: 20px 24px;
      box-sizing: border-box;
    }
    h3 {
      margin: 0 0 16px;
      font-size: 1.1rem;
    }
    .field {
      display: flex;
      flex-direction: column;
      gap: 6px;
      margin-bottom: 16px;
      font-size: 0.9rem;
    }
    .field span {
      font-weight: 600;
    }
    .field small {
      color: var(--color-text-muted);
      line-height: 1.4;
    }
    input,
    select {
      padding: 8px;
      border-radius: 6px;
      border: 1px solid var(--color-border);
      background: var(--color-surface);
      color: var(--color-text);
      font-size: 0.9rem;
    }
    .actions {
      display: flex;
      justify-content: flex-end;
      gap: 10px;
    }
    button {
      padding: 8px 18px;
      border-radius: 6px;
      cursor: pointer;
      font-weight: 600;
    }
    .btn-cancel {
      background: transparent;
      color: var(--color-text-muted);
      border: 1px solid var(--color-border);
    }
    .btn-confirm {
      background: var(--color-accent);
      color: var(--color-on-accent);
      border: none;
    }
    .btn-confirm:disabled {
      opacity: 0.5;
      cursor: default;
    }
  `,
})
export class SettingsModalComponent implements OnInit {
  @Input({ required: true }) settings!: UserSettings;
  @Output() saved = new EventEmitter<UserSettings>();
  @Output() closed = new EventEmitter<void>();

  readonly themes: { id: ThemeId; label: string }[] = [
    { id: 'light', label: 'Light' },
    { id: 'dark', label: 'Dark' },
  ];

  draft!: UserSettings;

  ngOnInit() {
    this.draft = { ...this.settings };
  }

  isValid(): boolean {
    const days = this.draft.archiveDoneAfterDays;
    return Number.isInteger(days) && days >= 0 && days <= 3650;
  }

  save() {
    if (this.isValid()) this.saved.emit({ ...this.draft });
  }
}
