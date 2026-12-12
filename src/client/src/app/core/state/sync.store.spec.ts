import { TestBed } from '@angular/core/testing';
import { of } from 'rxjs';

import { ShadowSyncConflict, ShadowSyncState } from '../models';
import { ApiService } from '../services/api.service';
import { SyncStore } from './sync.store';

describe('SyncStore', () => {
  it('loads status and fetches conflicts when conflict_count > 0', () => {
    const conflictState: ShadowSyncState = {
      linked: true,
      remote_url: 'http://rpi/hub',
      device_name: 'Shadow (think)',
      status: 'conflict',
      pending_count: 1,
      conflict_count: 1,
      last_synced_at: '2026-12-12T20:00:00Z',
      last_error: null,
    };
    const conflictItem: ShadowSyncConflict = {
      conflict_id: 'cf-1',
      op_id: 'op-1',
      entity_kind: 'task',
      project_id: 'p1',
      target_id: '10',
      label: 'Task A',
      action: 'update task',
      conflicting_fields: ['description'],
      local_fields: { description: 'Local' },
      server_fields: { description: 'Server' },
      server_entity: null,
      deleted_on_server: false,
      created_at: '2026-12-12T20:00:00Z',
    };

    const apiMock = {
      getShadowSyncStatus: jasmine.createSpy().and.returnValue(of(conflictState)),
      getShadowSyncConflicts: jasmine.createSpy().and.returnValue(of([conflictItem])),
      triggerShadowSync: jasmine
        .createSpy()
        .and.returnValue(of({ ...conflictState, status: 'synced', conflict_count: 0 })),
      resolveShadowSyncConflict: jasmine
        .createSpy()
        .and.returnValue(of({ ...conflictState, status: 'synced', conflict_count: 0, pending_count: 0 })),
    };

    TestBed.configureTestingModule({
      providers: [SyncStore, { provide: ApiService, useValue: apiMock }],
    });

    const store = TestBed.inject(SyncStore);
    store.load();

    expect(store.state().linked).toBeTrue();
    expect(store.state().status).toBe('conflict');
    expect(store.conflicts().length).toBe(1);
    expect(store.conflicts()[0].conflict_id).toBe('cf-1');

    const onDone = jasmine.createSpy('onDone');
    store.resolveConflict('cf-1', 'keep_server', onDone);
    expect(apiMock.resolveShadowSyncConflict).toHaveBeenCalledWith('cf-1', 'keep_server');
    expect(store.state().status).toBe('synced');
    expect(store.conflicts().length).toBe(0);
    expect(onDone).toHaveBeenCalled();
  });
});
