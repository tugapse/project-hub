import { Project, ProjectStatus, Task } from '../models';
import { archiveDoneTasksNow, restoreArchivedTask, updateDoneTasks } from './done-tasks';

const NOW = new Date('2026-12-08T12:00:00.000Z');
const daysAgo = (days: number) => new Date(NOW.getTime() - days * 86_400_000).toISOString();

function task(id: number, completedAt: string | null = null): Task {
  return { id, content: `t${id}`, description: '', color: '', icon: '', checklistTitle: '', checklist: [], notes: '', completedAt };
}

function project(todo: Task[], done: Task[], archived: Task[] = []): Project {
  return {
    id: 'p',
    name: 'P',
    status: ProjectStatus.ACTIVE,
    columns: [
      { id: 'todo', title: 'To Do', tasks: todo },
      { id: 'doing', title: 'Doing', tasks: [] },
      { id: 'done', title: 'Done', tasks: done },
    ],
    archivedTasks: archived,
  };
}

describe('updateDoneTasks', () => {
  it('stamps done tasks that have no completion time', () => {
    const p = project([], [task(1)]);
    expect(updateDoneTasks([p], 14, NOW)).toBeTrue();
    expect(p.columns[2].tasks[0].completedAt).toBe(NOW.toISOString());
  });

  it('clears the completion time of tasks moved out of done', () => {
    const p = project([task(1, daysAgo(1))], []);
    expect(updateDoneTasks([p], 14, NOW)).toBeTrue();
    expect(p.columns[0].tasks[0].completedAt).toBeNull();
  });

  it('archives done tasks older than the limit and keeps recent ones', () => {
    const p = project([], [task(1, daysAgo(20)), task(2, daysAgo(2))], [task(9, daysAgo(40))]);
    expect(updateDoneTasks([p], 14, NOW)).toBeTrue();
    expect(p.columns[2].tasks.map((t) => t.id)).toEqual([2]);
    expect(p.archivedTasks.map((t) => t.id)).toEqual([1, 9]);
  });

  it('never archives when the limit is 0', () => {
    const p = project([], [task(1, daysAgo(400))]);
    expect(updateDoneTasks([p], 0, NOW)).toBeFalse();
    expect(p.columns[2].tasks.length).toBe(1);
  });

  it('reports no change when nothing needs doing', () => {
    expect(updateDoneTasks([project([task(1)], [task(2, daysAgo(1))])], 14, NOW)).toBeFalse();
  });
});

describe('restoreArchivedTask', () => {
  it('moves the task back to the top of done with a fresh completion time', () => {
    const p = project([], [task(2, daysAgo(1))], [task(1, daysAgo(30))]);
    expect(restoreArchivedTask(p, 1, NOW)).toBeTrue();
    expect(p.archivedTasks).toEqual([]);
    expect(p.columns[2].tasks.map((t) => t.id)).toEqual([1, 2]);
    expect(p.columns[2].tasks[0].completedAt).toBe(NOW.toISOString());
  });
});

describe('archiveDoneTasksNow', () => {
  it('archives the chosen done tasks at once, keeping their completion time', () => {
    const p = project([], [task(1, daysAgo(1)), task(2, daysAgo(2)), task(3)], [task(9, daysAgo(40))]);
    expect(archiveDoneTasksNow(p, [1, 3], NOW)).toBeTrue();
    expect(p.columns[2].tasks.map((t) => t.id)).toEqual([2]);
    expect(p.archivedTasks.map((t) => t.id)).toEqual([1, 3, 9]);
    expect(p.archivedTasks[0].completedAt).toBe(daysAgo(1));
    expect(p.archivedTasks[1].completedAt).toBe(NOW.toISOString());
  });

  it('never archives tasks outside the done column', () => {
    const p = project([task(1)], []);
    expect(archiveDoneTasksNow(p, [1], NOW)).toBeFalse();
    expect(p.columns[0].tasks.length).toBe(1);
    expect(p.archivedTasks).toEqual([]);
  });
});
