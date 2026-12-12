import { Component, Input, Output, EventEmitter } from '@angular/core';
import { CommonModule } from '@angular/common';
import { CdkDragDrop, DragDropModule } from '@angular/cdk/drag-drop';
import { ColumnComponent } from './column/column.component';
import { Project, Task, Column } from '../../core/models';

export interface TaskMoveEvent {
  task: Task;
  targetColumnId: string;
  beforeTaskId: number | null;
}

@Component({
  selector: 'app-board',
  standalone: true,
  imports: [CommonModule, DragDropModule, ColumnComponent],
  templateUrl: './board.component.html',
  styleUrls: ['./board.component.css'],
})
export class BoardComponent {
  @Input() currentProject: Project | null = null;

  @Output() taskOpened = new EventEmitter<Task>();
  @Output() taskAdded = new EventEmitter<{ column: Column; content: string }>();
  @Output() taskMoved = new EventEmitter<TaskMoveEvent>();
  @Output() taskDeleted = new EventEmitter<{ column: Column; task: Task }>();
  @Output() taskRestored = new EventEmitter<Task>();
  @Output() tasksArchived = new EventEmitter<Task[]>();

  selectedColumnId: string | null = null;

  get activeColumnId(): string | null {
    const cols = this.currentProject?.columns ?? [];
    if (cols.length === 0) return null;
    if (this.selectedColumnId && cols.some((c) => c.id === this.selectedColumnId)) {
      return this.selectedColumnId;
    }
    return cols[0].id;
  }

  selectColumn(columnId: string) {
    this.selectedColumnId = columnId;
  }

  openTaskPopup(task: Task) {
    this.taskOpened.emit(task);
  }

  deleteTask(event: { column: Column; task: Task }) {
    this.taskDeleted.emit(event);
  }

  drop(event: CdkDragDrop<Task[]>, targetColumn: Column) {
    const sameContainer = event.previousContainer === event.container;
    if (sameContainer && event.previousIndex === event.currentIndex) return;

    const movedTask = event.previousContainer.data[event.previousIndex];
    if (!movedTask) return;

    const targetList = [...event.container.data];
    if (sameContainer) {
      targetList.splice(event.previousIndex, 1);
    }
    const beforeTaskId = targetList[event.currentIndex]?.id ?? null;

    this.taskMoved.emit({
      task: movedTask,
      targetColumnId: targetColumn.id,
      beforeTaskId,
    });
  }
}
