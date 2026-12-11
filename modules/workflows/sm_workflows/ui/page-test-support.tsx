/** Shared harness for the workflows page tests: an Inertia stand-in and a DOM mount. */

import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { vi } from 'vitest';

// `@simple-module-py/ui` is compiled against a global `React`.
(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

export const router = { get: vi.fn(), reload: vi.fn(), visit: vi.fn() };

const remembered = new Map<string, unknown>();

/** Clear Inertia `useRemember` state between tests. */
export function clearRemembered(): void {
  remembered.clear();
}

function useRemember<T>(
  initialState: T,
  key = 'default',
): [T, React.Dispatch<React.SetStateAction<T>>] {
  const [state, setState] = React.useState<T>(() =>
    remembered.has(key) ? (remembered.get(key) as T) : initialState,
  );
  React.useEffect(() => {
    remembered.set(key, state);
  }, [key, state]);
  return [state, setState];
}

function Head() {
  return null;
}

function Link({ href, children, ...rest }: { href: string; children: React.ReactNode }) {
  return (
    <a href={href} {...rest}>
      {children}
    </a>
  );
}

export function inertiaMock() {
  return {
    Head,
    Link,
    router,
    usePage: () => ({ url: '/admin/workflows/', props: { csrfToken: 'csrf' } }),
    useRemember,
  };
}

export interface Call {
  url: string;
  method: string;
  body: unknown;
}

/** Answer `fetch` from `routes` (`"POST /path"` → [status, body]); record each call. */
export function stubFetch(routes: Record<string, [number, unknown]>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request) => {
      const url = new URL(input.url).pathname;
      const text = await input.text();
      calls.push({ url, method: input.method, body: text ? JSON.parse(text) : null });
      const [status, body] = routes[`${input.method} ${url}`] ?? [500, { detail: 'unexpected' }];
      return Response.json(body, { status });
    }),
  );
  return calls;
}

export interface Mounted {
  host: HTMLDivElement;
  rerender: (node: React.ReactNode) => Promise<void>;
  unmount: () => void;
}

export async function mount(node: React.ReactNode): Promise<Mounted> {
  const host = document.createElement('div');
  document.body.append(host);
  const root: Root = createRoot(host);
  await act(async () => root.render(node));
  return {
    host,
    rerender: async (next: React.ReactNode) => {
      await act(async () => root.render(next));
    },
    unmount: () => {
      act(() => root.unmount());
      host.remove();
    },
  };
}

export async function click(element: Element | null | undefined): Promise<void> {
  if (!element) throw new Error('nothing to click');
  await act(async () => (element as HTMLElement).click());
}

export async function flush(): Promise<void> {
  await act(async () => {
    for (let i = 0; i < 5; i++) await Promise.resolve();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

export function button(label: string, scope: ParentNode = document): HTMLButtonElement | null {
  return [...scope.querySelectorAll('button')].find((b) => b.textContent?.trim() === label) ?? null;
}

/** Set a form control's value the way React's change tracking notices. */
export async function setValue(
  element: HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement,
  value: string,
): Promise<void> {
  const proto = Object.getPrototypeOf(element) as object;
  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
  await act(async () => {
    setter?.call(element, value);
    const type = element instanceof HTMLSelectElement ? 'change' : 'input';
    element.dispatchEvent(new Event(type, { bubbles: true }));
  });
}

/** Flatten a locale catalogue to `prefix.key` messages for `updateI18n`. */
export function flat(
  node: Record<string, unknown>,
  prefix: string,
  out: Record<string, string> = {},
): Record<string, string> {
  for (const [name, value] of Object.entries(node)) {
    if (typeof value === 'string') out[`${prefix}.${name}`] = value;
    else flat(value as Record<string, unknown>, `${prefix}.${name}`, out);
  }
  return out;
}
