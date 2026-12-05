/**
 * Module-local i18n helper for `@simple-module-py/workflows`.
 *
 * Derives `keys.workflows.<section>.<name>` from `locales/en.json` at compile time
 * so any missing key is a type error at the call site.
 */

import { t as frameworkT, useT as useFrameworkT } from '@simple-module-py/i18n';
import { useMemo } from 'react';

import en from '../../locales/en.json';

const NAMESPACE = 'workflows';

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

const english: Record<string, string> = flatten(en, NAMESPACE, {});

export type TranslateParams = Record<string, unknown>;
export type Translate = (key: string, params?: TranslateParams) => string;

export function translate(key: string, params?: TranslateParams): string {
  return frameworkT(key, { defaultValue: english[key] ?? key, ...params });
}

export function useT(): { t: Translate; locale: string | undefined } {
  const { t, i18n } = useFrameworkT();
  // The console's language, for `Intl` date formatting (the browser's own is not it).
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
