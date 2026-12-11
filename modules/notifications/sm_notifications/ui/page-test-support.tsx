/** Shared harness for the notifications UI tests: an Inertia stand-in and a DOM mount. */

import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { vi } from 'vitest';

// `@simple-module-py/ui` is compiled against a global `React`.
(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

export const router = {
  get: vi.fn(),
  reload: vi.fn((options?: { onFinish?: () => void }) => options?.onFinish?.()),
  visit: vi.fn(),
  on: vi.fn((_event: string, _handler: (...args: never[]) => void) => vi.fn()),
};
export const page = { props: {} as Record<string, unknown> };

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
    usePage: () => ({ url: '/notifications', props: page.props }),
    useRemember,
  };
}

export interface Call {
  url: string;
  method: string;
  body: unknown;
}

export type StubReply = [number, unknown];
export type StubRoute = StubReply | StubReply[];

/** Answer `fetch` from `routes` (`"GET /path"` → [status, body] or sequence); record each call. */
export function stubFetch(routes: Record<string, StubRoute>): Call[] {
  const calls: Call[] = [];
  const counts = new Map<string, number>();
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request) => {
      const url = new URL(input.url);
      const full = url.pathname + url.search;
      const text = await input.text();
      calls.push({ url: full, method: input.method, body: text ? JSON.parse(text) : null });
      const key = `${input.method} ${full}`;
      const route = routes[key];
      let reply: StubReply;
      if (!route) {
        reply = [500, { detail: 'unexpected' }];
      } else if (Array.isArray(route[0])) {
        const seq = route as StubReply[];
        const idx = counts.get(key) ?? 0;
        counts.set(key, idx + 1);
        reply = seq[Math.min(idx, seq.length - 1)] ?? [500, { detail: 'unexpected' }];
      } else {
        reply = route as StubReply;
      }
      const [status, body] = reply;
      return status === 204 ? new Response(null, { status }) : Response.json(body, { status });
    }),
  );
  return calls;
}

export interface Mounted {
  host: HTMLDivElement;
  unmount: () => void;
}

export async function mount(node: React.ReactNode): Promise<Mounted> {
  const host = document.createElement('div');
  document.body.append(host);
  const root: Root = createRoot(host);
  await act(async () => root.render(node));
  return {
    host,
    unmount: () => {
      act(() => root.unmount());
      host.remove();
    },
  };
}

export async function click(element: Element | null | undefined): Promise<void> {
  if (!element) throw new Error('nothing to click');
  await act(async () => {
    element.dispatchEvent(
      new MouseEvent('mousedown', { bubbles: true, cancelable: true, button: 0 }),
    );
  });
  await act(async () => {
    (element as HTMLElement).click();
  });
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
