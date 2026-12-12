import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { Project, ProjectStatus } from '../models';
import { ProjectStore } from './project.store';

describe('ProjectStore', () => {
  let store: ProjectStore;
  let http: HttpTestingController;

  beforeEach(() => {
    localStorage.removeItem('last-project-id:');
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    store = TestBed.inject(ProjectStore);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    http.verify();
  });

  function addProject(name = 'Test'): Project {
    store.add(name);
    const optimistic = store.currentProject()!;
    const req = http.expectOne('api/projects');
    expect(req.request.method).toBe('POST');
    req.flush(optimistic);
    return store.currentProject()!;
  }

  it('creates new projects as not started via POST api/projects', () => {
    const project = addProject();
    expect(project.status).toBe(ProjectStatus.NOT_STARTED);
    expect(store.syncState()).toBe('synced');
  });

  it('keeps a project not started while tasks are only in the first column', () => {
    const project = addProject();
    store.addTask(project, project.columns[0], 'Task 1');
    const req = http.expectOne(`api/projects/${project.id}/columns/todo/tasks`);
    expect(req.request.method).toBe('POST');
    req.flush(project.columns[0].tasks[0], { headers: { 'X-Project-Status': 'not_started' } });
    expect(store.currentProject()!.status).toBe(ProjectStatus.NOT_STARTED);
  });

  it('promotes a not started project to active when a task leaves the first column', () => {
    const project = addProject();
    store.addTask(project, project.columns[0], 'Task 1');
    const addReq = http.expectOne(`api/projects/${project.id}/columns/todo/tasks`);
    const task = project.columns[0].tasks[0];
    addReq.flush(task, { headers: { 'X-Project-Status': 'not_started' } });

    store.moveTask(project, task, 'doing', null);
    expect(project.status).toBe(ProjectStatus.ACTIVE);
    const moveReq = http.expectOne(`api/projects/${project.id}/tasks/${task.id}/move`);
    expect(moveReq.request.method).toBe('POST');
    expect(moveReq.request.body).toEqual({ column: 'doing', before: null });
    moveReq.flush(task, { headers: { 'X-Project-Status': 'active' } });
    expect(store.currentProject()!.status).toBe(ProjectStatus.ACTIVE);
  });

  it('does not auto-change archived projects', () => {
    const project = addProject();
    store.setStatus(project, ProjectStatus.ARCHIVED);
    http.expectOne(`api/projects/${project.id}`).flush({ ...project, status: ProjectStatus.ARCHIVED });

    const current = store.currentProject()!;
    store.addTask(current, current.columns[2], 'Done task');
    const addReq = http.expectOne(`api/projects/${current.id}/columns/done/tasks`);
    addReq.flush(current.columns[2].tasks[0], { headers: { 'X-Project-Status': 'archived' } });
    expect(store.currentProject()!.status).toBe(ProjectStatus.ARCHIVED);
  });

  it('sends only changed fields on PATCH updateTask', () => {
    const project = addProject();
    store.addTask(project, project.columns[0], 'Original');
    const task = project.columns[0].tasks[0];
    http.expectOne(`api/projects/${project.id}/columns/todo/tasks`).flush(task);

    store.updateTask({ ...task, content: 'Edited' });
    const req = http.expectOne(`api/projects/${project.id}/tasks/${task.id}`);
    expect(req.request.method).toBe('PATCH');
    expect(req.request.body).toEqual({ content: 'Edited' });
    req.flush({ ...task, content: 'Edited' });
    expect(store.currentProject()!.columns[0].tasks[0].content).toBe('Edited');
  });

  it('rolls back optimistic changes when a granular request fails', () => {
    const project = addProject('Initial');
    store.rename(project, 'Broken Name');
    expect(store.currentProject()!.name).toBe('Broken Name');

    const req = http.expectOne(`api/projects/${project.id}`);
    expect(req.request.method).toBe('PATCH');
    req.flush({ detail: 'Server error' }, { status: 500, statusText: 'Server Error' });

    expect(store.currentProject()!.name).toBe('Initial');
    expect(store.syncState()).toBe('error');
  });
});
