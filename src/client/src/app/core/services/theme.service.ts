import { Injectable, signal } from '@angular/core';

// Theme ids from base-theme (see vendor/base-theme/src/themes.json).
const DARK_THEME = 'dark';
const LIGHT_THEME = 'light';
const DEFAULT_THEME = LIGHT_THEME;
const STORAGE_KEY = 'preferred-theme';

@Injectable({ providedIn: 'root' })
export class ThemeService {
  readonly isDarkMode = signal(false);

  init() {
    this.apply(localStorage.getItem(STORAGE_KEY) ?? DEFAULT_THEME);
  }

  toggle() {
    const theme = this.isDarkMode() ? LIGHT_THEME : DARK_THEME;
    this.apply(theme);
    localStorage.setItem(STORAGE_KEY, theme);
  }

  private apply(theme: string) {
    this.isDarkMode.set(theme !== LIGHT_THEME);
    document.documentElement.setAttribute('data-theme', theme);
  }
}
