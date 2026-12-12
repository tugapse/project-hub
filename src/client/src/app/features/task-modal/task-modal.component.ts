import { CdkDragDrop, moveItemInArray, DragDropModule } from "@angular/cdk/drag-drop";
import { CommonModule } from "@angular/common";
import { Component, EventEmitter, Input, Output, inject } from "@angular/core";
import { FormsModule } from "@angular/forms";
import { TASK_COLORS, TASK_ICONS, Column, Task, ChecklistItem } from '../../core/models';
import { ConfirmService } from '../../core/services/confirm.service';

type TaskTab = 'checklist' | 'appearance';

@Component({
  selector: 'task-modal',
  standalone: true,
  imports: [CommonModule, FormsModule, DragDropModule],
  templateUrl: './task-modal.component.html',
  styleUrls: ['./task-modal.component.css'],
  host: {
    '(document:keydown.escape)': 'onEscape($event)',
    '(document:keydown.control.enter)': 'onSaveShortcut($event)',
    '(document:keydown.meta.enter)': 'onSaveShortcut($event)',
  },
})
export class TaskModalComponent {
  private readonly confirm = inject(ConfirmService);

  drop(event: CdkDragDrop<ChecklistItem[]>) {
    if (this.editingTask && this.editingTask.checklist) {
      moveItemInArray(this.editingTask.checklist, event.previousIndex, event.currentIndex);
    }
  }

  public readonly TASK_COLORS = TASK_COLORS;
  public readonly TASK_ICONS = TASK_ICONS;

  /** Tabs of the side panel; add an entry here and a matching `@case` in the template. */
  public readonly tabs: { id: TaskTab; label: string }[] = [
    { id: 'checklist', label: 'Checklist' },
    { id: 'appearance', label: 'Appearance' },
  ];
  activeTab: TaskTab = 'checklist';

  @Input() editingTask: Task | null = null;
  @Input() showPopup: boolean = false;
  /** Columns of the current project, for moving the task directly from the modal. */
  @Input() columns: Column[] = [];
  /** Id of the column the task currently lives in (null if archived). */
  @Input() currentColumnId: string | null = null;
  /** Shows the archive button; true for done tasks still on the board. */
  @Input() canArchive = false;

  @Output() update = new EventEmitter<Task>();
  @Output() close = new EventEmitter<void>();
  /** Save the edits, then archive the task. */
  @Output() archive = new EventEmitter<Task>();
  /** Save the edits, then move the task to the chosen column. */
  @Output() movedToColumn = new EventEmitter<string>();

  addChecklistItem(text: string) {
    if (text && this.editingTask) {
      if (!this.editingTask.checklist) {
        this.editingTask.checklist = [];
      }
      this.editingTask.checklist.push({ text, completed: false });
    }
  }

  async deleteChecklistItem(item: ChecklistItem) {
    const checklist = this.editingTask?.checklist;
    if (!checklist) return;
    const confirmed = await this.confirm.confirm({
      title: 'Delete item',
      message: item.text
        ? `Are you sure you want to delete "${item.text}"?`
        : 'Are you sure you want to delete this item?',
    });
    // Look the item up again: the list may have been reordered while the dialog was open.
    const index = checklist.indexOf(item);
    if (confirmed && index !== -1) {
      checklist.splice(index, 1);
    }
  }

  getChecklistProgress(task: Task): { completed: number, percentage: number } {
    if (!task.checklist || task.checklist.length === 0) {
      return { completed: 0, percentage: 0 };
    }
    const completed = task.checklist.filter((item: ChecklistItem) => item.completed).length;
    const percentage = (completed / task.checklist.length) * 100;
    return { completed, percentage };
  }

  saveAndClose() {
    if (!this.editingTask) return;
    this.update.emit(this.editingTask);
  }

  onEscape(event: Event) {
    // The confirm dialog handles Escape itself (and marks it handled) while it is open.
    if (!this.showPopup || event.defaultPrevented || this.confirm.pending()) return;
    this.cancel();
  }

  onSaveShortcut(event: Event) {
    if (!this.showPopup || this.confirm.pending()) return;
    event.preventDefault();
    this.saveAndClose();
  }

  cancel() {
    this.close.emit();
  }

  updateTask(key: 'color' | 'icon', value: string) {
    if (!this.editingTask) return;
    if (key === 'color') this.editingTask.color = value;
    if (key === 'icon') this.editingTask.icon = value;
  }
}