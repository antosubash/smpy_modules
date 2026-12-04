import en from '../../locales/en.json';

const NAMESPACE = 'realtime';

/** Match the catalogue shape while widening each dotted key to string. */
type KeyTree<T> = {
  [K in keyof T]: T[K] extends string ? string : KeyTree<T[K]>;
};

function build(node: Record<string, unknown>, prefix: string): Record<string, unknown> {
  const keys: Record<string, unknown> = {};
  for (const [name, value] of Object.entries(node)) {
    const path = `${prefix}.${name}`;
    keys[name] = typeof value === 'string' ? path : build(value as Record<string, unknown>, path);
  }
  return keys;
}

export const keys: Record<typeof NAMESPACE, KeyTree<typeof en>> = {
  [NAMESPACE]: build(en, NAMESPACE) as KeyTree<typeof en>,
};
