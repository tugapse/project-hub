import { Injectable, inject, signal } from '@angular/core';
import { ShadowSyncConflict, ShadowSyncState } from '../models/sync.model';
import { ApiService } from '../services/api.service';

const DEFAULT_STATE: ShadowSyncState = {
  linked: false,
  remote_url: null,
  device_name: null,
  status: 'disabled',
  pending_count: 0,
  conflict_count: 0,
  last_synced_at: null,
  last_error: null,
};

@Injectable({ providedIn: 'root' })
export class SyncStore {
  private api = inject(ApiService);

  readonly state = signal<ShadowSyncState>(DEFAULT_STATE);
  readonly conflicts = signal<ShadowSyncConflict[]>([]);
  readonly resolvingId = signal<string | null>(null);

  load(): void {
    this.refresh();
  }

  refresh(): void {
    this.api.getShadowSyncStatus().subscribe({
      next: (snap) => {
        this.state.set(snap);
        if (snap.linked && snap.conflict_count > 0) {
          this.loadConflicts();
        } else {
          this.conflicts.set([]);
        }
      },
      error: () => {
        // Older servers without /api/sync remain cleanly in disabled mode.
      },
    });
  }

  applyStatusEvent(snap: ShadowSyncState): void {
    this.state.set(snap);
    if (snap.linked && snap.conflict_count > 0) {
      this.loadConflicts();
    } else if (snap.conflict_count === 0) {
      this.conflicts.set([]);
    }
  }

  loadConflicts(): void {
    this.api.getShadowSyncConflicts().subscribe({
      next: (list) => this.conflicts.set(list),
      error: () => {},
    });
  }

  triggerSync(): void {
    if (!this.state().linked) return;
    this.state.update((s) => ({ ...s, status: 'syncing' }));
    this.api.triggerShadowSync().subscribe({
      next: (snap) => this.applyStatusEvent(snap),
      error: () => this.refresh(),
    });
  }

  resolveConflict(conflictId: string, resolution: 'keep_local' | 'keep_server', onDone?: () => void): void {
    this.resolvingId.set(conflictId);
    this.api.resolveShadowSyncConflict(conflictId, resolution).subscribe({
      next: (snap) => {
        this.resolvingId.set(null);
        this.applyStatusEvent(snap);
        onDone?.();
      },
      error: () => {
        this.resolvingId.set(null);
        this.refresh();
      },
    });
  }
}
