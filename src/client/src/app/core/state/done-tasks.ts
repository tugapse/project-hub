import { DONE_COLUMN_ID, Project } from '../models';

const DAY_MS = 24 * 60 * 60 * 1000;

/**
 * Keeps `completedAt` in step with the board and archives stale done tasks.
 *
 * - A task in the done column without `completedAt` gets stamped with `now`.
 * - A task in any other column loses its `completedAt`.
 * - When `archiveAfterDays` > 0, done tasks completed at least that many days
 *   ago move from the board to `project.archivedTasks`.
 *
 * Mutates the projects in place; returns true if anything changed.
 */
export function updateDoneTasks(projects: Project[], archiveAfterDays: number, now: Date): boolean {
  let changed = false;
  const cutoff = now.getTime() - archiveAfterDays * DAY_MS;

  for (const project of projects) {
    for (const column of project.columns) {
      const isDone = column.id === DONE_COLUMN_ID;
      for (const task of column.tasks) {
        if (isDone && !task.completedAt) {
          task.completedAt = now.toISOString();
          changed = true;
        } else if (!isDone && task.completedAt) {
          task.completedAt = null;
          changed = true;
        }
      }
      if (isDone && archiveAfterDays > 0) {
        const stale = column.tasks.filter((t) => Date.parse(t.completedAt!) <= cutoff);
        if (stale.length > 0) {
          column.tasks = column.tasks.filter((t) => !stale.includes(t));
          project.archivedTasks = [...stale, ...(project.archivedTasks ?? [])];
          changed = true;
        }
      }
    }
  }
  return changed;
}

/** Moves an archived task back to the done column, as if it was just completed. */
export function restoreArchivedTask(project: Project, taskId: number, now: Date): boolean {
  const task = project.archivedTasks.find((t) => t.id === taskId);
  const done = project.columns.find((c) => c.id === DONE_COLUMN_ID);
  if (!task || !done) return false;
  project.archivedTasks = project.archivedTasks.filter((t) => t !== task);
  task.completedAt = now.toISOString();
  done.tasks.unshift(task);
  return true;
}
