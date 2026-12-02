import { t as frameworkT, useT as useFrameworkT } from '@simple-module-py/i18n';
import { useMemo } from 'react';

import en from '../../locales/en.json';

const NAMESPACE = 'geowiki_demo';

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

function flatten(node: Record<string, unknown>, prefix: string, out: Record<string, string>) {
  for (const [name, value] of Object.entries(node)) {
    const path = `${prefix}.${name}`;
    if (typeof value === 'string') {
      out[path] = value;
    } else {
      flatten(value as Record<string, unknown>, path, out);
    }
  }
}

export const keys: Record<typeof NAMESPACE, KeyTree<typeof en>> = {
  [NAMESPACE]: build(en, NAMESPACE) as KeyTree<typeof en>,
};

const english: Record<string, string> = {};
flatten(en, NAMESPACE, english);

export function t(key: string, params?: Record<string, unknown>): string {
  return frameworkT(key, { defaultValue: english[key] ?? key, ...params });
}

export function useT(): (key: string, params?: Record<string, unknown>) => string {
  const { t: ft } = useFrameworkT();
  return useMemo(
    () => (key: string, params?: Record<string, unknown>) =>
      ft(key, { defaultValue: english[key] ?? key, ...params }),
    [ft],
  );
}
