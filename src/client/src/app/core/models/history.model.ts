import { Project } from './project.model';

export interface HistoryAuthor {
  username: string;
  kind: 'session' | 'api' | 'system' | string;
  label: string;
}

export interface HistoryEntry {
  id: string;
  timestamp: string;
  author: HistoryAuthor;
  operation: string;
  summary: string;
  project_id?: string | null;
  project_name?: string | null;
  target_id?: string | null;
  undone: boolean;
}

export interface SnapshotSummary {
  id: string;
  date: string;
  timestamp: string;
  project_count: number;
  task_count: number;
}

export interface HistoryListResponse {
  operations: HistoryEntry[];
  snapshots: SnapshotSummary[];
}

export interface HistoryRestoreResponse {
  status: string;
  entry: HistoryEntry;
  projects: Project[];
}
