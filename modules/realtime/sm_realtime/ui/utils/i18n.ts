import en from '../../locales/en.json';

const NAMESPACE = 'realtime';

/** Derive the dotted translation keys from the catalogue. */
type KeyTree<T, Prefix extends string> = {
  [K in keyof T & string]: T[K] extends string ? `${Prefix}.${K}` : KeyTree<T[K], `${Prefix}.${K}`>;
};

type LeafKeys<T> = T extends string ? T : { [K in keyof T]: LeafKeys<T[K]> }[keyof T];
type RealtimeKeys = KeyTree<typeof en, typeof NAMESPACE>;
type RealtimeResources = Readonly<Record<LeafKeys<RealtimeKeys>, ''>>;

declare module '@simple-module-py/i18n' {
  interface TranslationResources extends RealtimeResources {}
}

function build(node: Record<string, unknown>, prefix: string): Record<string, unknown> {
  const keys: Record<string, unknown> = {};
  for (const [name, value] of Object.entries(node)) {
    const path = `${prefix}.${name}`;
    keys[name] = typeof value === 'string' ? path : build(value as Record<string, unknown>, path);
  }
  return keys;
}

export const keys: Record<typeof NAMESPACE, RealtimeKeys> = {
  [NAMESPACE]: build(en, NAMESPACE) as RealtimeKeys,
};
