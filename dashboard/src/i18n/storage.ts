import type { Locale } from './types';

export const LOCALE_STORAGE_KEY = 'astrbot-locale';
export const LEGACY_LOCALE_STORAGE_KEY = 'astrbot_locale';

export const SUPPORTED_LOCALES: Locale[] = ['zh-CN', 'en-US', 'ru-RU', 'ja-JP'];

function isSupportedLocale(value: string | null): value is Locale {
  return value !== null && SUPPORTED_LOCALES.includes(value as Locale);
}

export function getStoredLocale(): Locale | null {
  if (typeof localStorage === 'undefined') return null;
  const current = localStorage.getItem(LOCALE_STORAGE_KEY);
  if (isSupportedLocale(current)) return current;
  const legacy = localStorage.getItem(LEGACY_LOCALE_STORAGE_KEY);
  if (isSupportedLocale(legacy)) {
    localStorage.setItem(LOCALE_STORAGE_KEY, legacy);
    localStorage.removeItem(LEGACY_LOCALE_STORAGE_KEY);
    return legacy;
  }
  return null;
}

export function storeLocale(locale: Locale): void {
  if (typeof localStorage === 'undefined') return;
  localStorage.setItem(LOCALE_STORAGE_KEY, locale);
  localStorage.removeItem(LEGACY_LOCALE_STORAGE_KEY);
}
