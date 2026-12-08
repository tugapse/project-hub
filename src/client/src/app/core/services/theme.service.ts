import { Injectable, signal } from '@angular/core';
import { DEFAULT_SETTINGS, ThemeId } from '../models';

// Theme ids from base-theme (see vendor/base-theme/src/themes.json).
// The theme lives in the user settings; localStorage only caches it so the
// right theme shows before sign-in and before the settings load.
const STORAGE_KEY = 'preferred-theme';

@Injectable({ providedIn: 'root' })
export class ThemeService {
  readonly theme = signal<ThemeId>(DEFAULT_SETTINGS.theme);
  readonly isDarkMode = () => this.theme() === 'dark';

  init() {
    this.apply(localStorage.getItem(STORAGE_KEY) === 'dark' ? 'dark' : 'light');
  }

  apply(theme: ThemeId) {
    this.theme.set(theme);
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem(STORAGE_KEY, theme);
  }
}
