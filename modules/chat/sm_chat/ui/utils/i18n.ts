/**
 * This module's half of the framework's i18n convention.
 *
 * The framework generates `keys` and the `t()` key union into the published
 * `@simple-module-py/i18n` only for locale directories inside its own
 * monorepo, so `keys.chat` does not exist there and `t('chat.x')` is a type
 * error. This module derives its own pieces — the same approach as the news
 * reference helper (see `modules/news/news/ui/utils/i18n.ts` for the long-form
 * rationale):
 *
 * - `keys`, the nested tree of dotted keys, derived from `locales/en.json` at
 *   compile time, so a key the JSON lacks is a type error at the call site.
 * - `useT` / `translate`, which resolve against the host's i18next instance
 *   supplying the English text from `locales/en.json` as `defaultValue`. The
 *   published `t()` overload requires `defaultValue` for widened `string` keys
 *   outside the framework union, and `configureI18n` sets `fallbackLng` to the
 *   negotiated locale rather than English — so supplying it centrally here is
 *   also why call sites carry no `defaultValue` of their own.
 *
 * The namespace prefix (`chat.`) is the one `ChatModule.locale_dirs()`
 * registers `locales/` under.
 */

import { t as frameworkT, useT as useFrameworkT } from '@simple-module-py/i18n';
import { useMemo } from 'react';

import en from '../../locales/en.json';

/** The namespace `ChatModule.locale_dirs()` registers `locales/` under. */
const NAMESPACE = 'chat';

/** The catalogue's shape with every leaf typed `string` (see news for why). */
type KeyTree<T> = {
  [K in keyof T]: T[K] extends string ? string : KeyTree<T[K]>;
};

function build(node: Record<string, unknown>, prefix: string): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [name, value] of Object.entries(node)) {
    const path = `${prefix}.${name}`;
    out[name] = typeof value === 'string' ? path : build(value as Record<string, unknown>, path);
  }
  return out;
}

/** Every key this module's catalogue defines, as `keys.chat.<section>.<name>`. */
export const keys: Record<typeof NAMESPACE, KeyTree<typeof en>> = {
  [NAMESPACE]: build(en, NAMESPACE) as KeyTree<typeof en>,
};

function flatten(node: Record<string, unknown>, prefix: string, out: Record<string, string>) {
  for (const [name, value] of Object.entries(node)) {
    const path = `${prefix}.${name}`;
    if (typeof value === 'string') out[path] = value;
    else flatten(value as Record<string, unknown>, path, out);
  }
  return out;
}

/**
 * Every key's English text, flat, for the helper's `defaultValue` fallback.
 * Kept centrally here so call sites never pass `defaultValue` themselves.
 */
const english: Record<string, string> = flatten(en, NAMESPACE, {});

/** Interpolation values — `{name}` placeholders. */
export type TranslateParams = Record<string, unknown>;

/** What every call site in this module translates with. */
export type Translate = (key: string, params?: TranslateParams) => string;

/** `t()` for code that runs outside React (the API client's error decoder). */
export function translate(key: string, params?: TranslateParams): string {
  return frameworkT(key, { defaultValue: english[key] ?? key, ...params });
}

/** `t()` for this module's keys, with the active console locale. */
export function useT(): { t: Translate; locale: string | undefined } {
  const { t, i18n } = useFrameworkT();
  const locale = i18n?.language || undefined;
  return useMemo(
    () => ({
      t: (key: string, params?: TranslateParams) =>
        t(key, { defaultValue: english[key] ?? key, ...params }),
      locale,
    }),
    [t, locale],
  );
}
