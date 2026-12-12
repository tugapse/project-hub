export enum ProjectStatus {
  NOT_STARTED = 'not_started',
  ACTIVE = 'active',
  ARCHIVED = 'archived',
}

export interface ChecklistItem {
  text: string;
  completed: boolean;
}

export interface Task {
  id: number;
  content: string;
  description: string;
  color: string;
  icon: string;
  checklistTitle: string;
  checklist: ChecklistItem[];
  notes: string;
  /** ISO time the task entered the done column; null while it is not done. */
  completedAt?: string | null;
  /** Monotonic revision number managed by the server for concurrency checks. */
  revision?: number;
}

export interface Column {
  id: string;
  title: string;
  tasks: Task[];
}

export interface Project {
  id: string;
  name: string;
  columns: Column[];
  status: ProjectStatus;
  /** Done tasks moved off the board after `UserSettings.archiveDoneAfterDays`. */
  archivedTasks: Task[];
  /** Monotonic revision number managed by the server for concurrency checks. */
  revision?: number;
}

/** Id of the column whose tasks count as done (and get archived). */
export const DONE_COLUMN_ID = 'done';

export const PROJECT_STATUS_LABELS: Record<ProjectStatus, string> = {
  [ProjectStatus.NOT_STARTED]: 'Not started',
  [ProjectStatus.ACTIVE]: 'Active',
  [ProjectStatus.ARCHIVED]: 'Archived',
};
