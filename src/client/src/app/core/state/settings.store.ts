import { Injectable, inject, signal } from '@angular/core';
import { DEFAULT_SETTINGS, UserSettings } from '../models';
import { ApiService } from '../services/api.service';
import { ThemeService } from '../services/theme.service';

/** The signed-in user's settings, loaded from and saved to the server. */
@Injectable({ providedIn: 'root' })
export class SettingsStore {
  private api = inject(ApiService);
  private theme = inject(ThemeService);

  readonly settings = signal<UserSettings>(DEFAULT_SETTINGS);
  /** False until the server answered, so nothing acts on the defaults by mistake. */
  readonly loaded = signal(false);

  load() {
    this.loaded.set(false);
    this.api.fetchSettings().subscribe((settings) => {
      this.settings.set({ ...DEFAULT_SETTINGS, ...settings });
      this.theme.apply(this.settings().theme);
      this.loaded.set(true);
    });
  }

  /** Applies the change at once and saves it; reverts if the server refuses it. */
  update(changes: Partial<UserSettings>) {
    const previous = this.settings();
    const next = { ...previous, ...changes };
    this.settings.set(next);
    this.theme.apply(next.theme);
    this.api.saveSettings(next).subscribe({
      error: () => {
        this.settings.set(previous);
        this.theme.apply(previous.theme);
      },
    });
  }

  toggleTheme() {
    this.update({ theme: this.settings().theme === 'dark' ? 'light' : 'dark' });
  }
}
