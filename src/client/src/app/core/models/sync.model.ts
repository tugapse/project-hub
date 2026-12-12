export type ShadowSyncStatus = 'disabled' | 'synced' | 'syncing' | 'offline' | 'conflict' | 'error';

export interface ShadowSyncState {
  linked: boolean;
  remote_url: string | null;
  device_name: string | null;
  status: ShadowSyncStatus;
  pending_count: number;
  conflict_count: number;
  last_synced_at: string | null;
  last_error: string | null;
}

export interface ShadowSyncConflict {
  conflict_id: string;
  op_id: string;
  entity_kind: 'project' | 'task';
  project_id: string;
  target_id: string;
  label: string;
  action: string;
  conflicting_fields: string[];
  local_fields: Record<string, unknown>;
  server_fields: Record<string, unknown>;
  server_entity: Record<string, unknown> | null;
  deleted_on_server: boolean;
  created_at: string;
}
