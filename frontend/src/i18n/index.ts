/**
 * Lightweight i18n framework.
 * Supports zh-CN / en-US / ja-JP / ko-KR, plus "system" (follow browser language).
 * Persists language preference via localStorage.
 *
 * zh-CN is bundled eagerly (default language — first paint must not wait on a
 * dynamic import). en-US / ja-JP / ko-KR are lazily loaded via
 * import.meta.glob so each becomes its own chunk and only downloads when the
 * user switches away from the default. During the brief load the previous
 * messages stay visible; `setLocale` notifies subscribers once ready.
 */
import { useCallback, useSyncExternalStore } from 'react';
import type { SupportedLocale, RealLocale, LocaleMessages } from './types';

export type { SupportedLocale, RealLocale, LocaleMessages } from './types';

// --- zh-CN: eager (default locale, needed for first paint) ---
// Each module exports a `Record<RealLocale, ...>`; we take only the 'zh-CN' slice.
const zhCNModules = import.meta.glob<{ default?: LocaleMessages }>('./locales/*.ts', {
  eager: true,
});
const zhCNSlices: Record<string, Record<string, string>> = {};
for (const [path, mod] of Object.entries(zhCNModules)) {
  // Each locale file exports a single named const (e.g. `export const accounts`),
  // so the module namespace has one entry; grab that value and take its zh-CN slice.
  const value = (mod as { [k: string]: LocaleMessages })['default']
    ?? (Object.values(mod as { [k: string]: LocaleMessages })[0] ?? {});
  zhCNSlices[path] = value['zh-CN'] ?? {};
}

const messages: Record<RealLocale, Record<string, string>> = {
  'zh-CN': Object.assign({}, ...Object.values(zhCNSlices)),
  'en-US': {},
  'ja-JP': {},
  'ko-KR': {},
};

// --- Other locales: lazy glob loaders (one chunk per language) ---
type LocaleLoader = () => Promise<Record<string, string>>;

function makeLocaleLoader(locale: RealLocale): LocaleLoader {
  const loaders = import.meta.glob<{ [k: string]: LocaleMessages }>('./locales/*.ts');
  return async () => {
    const entries = await Promise.all(
      Object.entries(loaders).map(async ([, loader]) => {
        const mod = await loader();
        const value = (mod as { [k: string]: LocaleMessages })['default']
          ?? (Object.values(mod as { [k: string]: LocaleMessages })[0] ?? {});
        return value[locale] ?? {};
      }),
    );
    return Object.assign({}, ...entries) as Record<string, string>;
  };
}

const lazyLoaders: Partial<Record<RealLocale, LocaleLoader>> = {
  'en-US': makeLocaleLoader('en-US'),
  'ja-JP': makeLocaleLoader('ja-JP'),
  'ko-KR': makeLocaleLoader('ko-KR'),
};
const loadingPromises = new Map<RealLocale, Promise<void>>();

function loadLocale(locale: RealLocale): void {
  const loader = lazyLoaders[locale];
  if (!loader || messages[locale] && Object.keys(messages[locale]).length > 0) return;
  if (loadingPromises.has(locale)) return;
  const p = loader().then((slices) => {
    messages[locale] = slices;
    _listeners.forEach((fn) => fn());
  });
  loadingPromises.set(locale, p);
  p.finally(() => loadingPromises.delete(locale));
}


const STORAGE_KEY = 'gaf_locale';

/** Detect browser language and map to a real locale. */
function detectBrowserLocale(): RealLocale {
  const browserLang = navigator.language;
  if (browserLang.startsWith('zh')) return 'zh-CN';
  if (browserLang.startsWith('ja')) return 'ja-JP';
  if (browserLang.startsWith('ko')) return 'ko-KR';
  return 'en-US';
}

/** Resolve a supported locale to a real locale (system -> browser detection). */
export function resolveLocale(locale: SupportedLocale): RealLocale {
  if (locale === 'system') return detectBrowserLocale();
  return locale;
}

/** Read stored locale from localStorage; fall back to browser language detection. */
export function getStoredLocale(): SupportedLocale {
  const stored = localStorage.getItem(STORAGE_KEY);
  if (stored === 'zh-CN' || stored === 'en-US' || stored === 'ja-JP' || stored === 'ko-KR' || stored === 'system') {
    return stored;
  }
  return detectBrowserLocale();
}

/** Persist locale preference to localStorage. */
export function setStoredLocale(locale: SupportedLocale): void {
  localStorage.setItem(STORAGE_KEY, locale);
}

/** Translate a key for a given locale (or the current global locale when omitted).
 *  Supports {{placeholder}} interpolation via the optional `params` argument.
 */
export function t(key: string, locale?: SupportedLocale, params?: Record<string, string | number | undefined>): string {
  const loc = resolveLocale(locale || getStoredLocale());
  // If the target locale's messages are not loaded yet (lazy locales), fall
  // back to zh-CN so the UI never flashes raw keys on switch.
  const template =
    messages[loc]?.[key] ?? (loc !== 'zh-CN' ? messages['zh-CN']?.[key] : undefined) ?? key;
  if (!params) return template;
  return template.replace(/\{\{(\w+)\}\}/g, (_, name: string) =>
    params[name] !== undefined ? String(params[name]) : `{{${name}}}`,
  );
}

let _locale: SupportedLocale = getStoredLocale();
let _listeners: Array<() => void> = [];

/** Sync <html lang="..."> with the resolved real locale (a11y + SEO). */
function syncDocumentLang(locale: SupportedLocale): void {
  if (typeof document !== 'undefined') {
    document.documentElement.lang = resolveLocale(locale);
  }
}

// Apply the persisted/system locale to <html lang> at module load.
syncDocumentLang(_locale);
// If the persisted locale is not zh-CN, start its lazy load right away so a
// hard reload directly into an English UI doesn't keep raw keys.
loadLocale(resolveLocale(_locale));

/** Return the current global locale. */
export function getLocale(): SupportedLocale {
  return _locale;
}

/** Return the current real locale (resolved from system if needed). */
export function getRealLocale(): RealLocale {
  return resolveLocale(_locale);
}

/** Set the global locale and notify all subscribers. */
export function setLocale(locale: SupportedLocale): void {
  if (locale === _locale) return;
  _locale = locale;
  setStoredLocale(locale);
  syncDocumentLang(locale);
  // Trigger lazy load; `loadLocale` notifies again once the chunk is ready.
  loadLocale(resolveLocale(locale));
  _listeners.forEach((fn) => fn());
}

/** Subscribe to locale changes; returns an unsubscribe function. */
export function subscribeLocale(fn: () => void): () => void {
  _listeners.push(fn);
  return () => {
    _listeners = _listeners.filter((f) => f !== fn);
  };
}

/**
 * React Hook that re-renders the component on locale change.
 * Uses useSyncExternalStore for tear-free reads.
 */
export function useLocale(): SupportedLocale {
  return useSyncExternalStore(subscribeLocale, getLocale, getLocale);
}

/**
 * React Hook returning a translate function bound to the current locale.
 * The function signature mirrors `t(key, params?)` (locale is auto-filled).
 * Components using this hook re-render on locale change.
 *
 * @example
 *   const t = useTranslation();
 *   t('login.username_required')           // simple lookup
 *   t('login.register_failed', { message }) // with interpolation
 */
export function useTranslation(): (key: string, params?: Record<string, string | number | undefined>) => string {
  const locale = useLocale();
  return useCallback(
    (key: string, params?: Record<string, string | number | undefined>) => t(key, locale, params),
    [locale],
  );
}
