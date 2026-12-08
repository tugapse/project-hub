export type ThemeId = 'light' | 'dark';

/** Per-user preferences, stored on the server. */
export interface UserSettings {
  /** Done tasks older than this many days are archived; 0 disables archiving. */
  archiveDoneAfterDays: number;
  theme: ThemeId;
}

export const DEFAULT_SETTINGS: UserSettings = {
  archiveDoneAfterDays: 14,
  theme: 'light',
};
