/** Shared happy-dom test helpers for webhooks UI tests. */

import type { ReactNode } from 'react';
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { vi } from 'vitest';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

export const router = {
  reload: vi.fn(),
  visit: vi.fn(),
};

export function inertiaMock() {
  return {
    Head: ({ title }: { title?: string }) => {
      if (title) document.title = title;
      return null;
    },
    router,
    usePage: () => ({ url: '/admin/webhooks', props: {} }),
  };
}

export async function mount(element: ReactNode) {
  const host = document.createElement('div');
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => {
    root.render(element);
  });
  return {
    host,
    unmount: () => {
      act(() => root.unmount());
      host.remove();
    },
  };
}

export function button(label: string, container: HTMLElement): HTMLButtonElement | null {
  const buttons = Array.from(container.querySelectorAll('button'));
  return buttons.find((b) => b.textContent?.trim() === label) ?? null;
}

export async function click(el: HTMLElement | null) {
  if (!el) throw new Error('Element to click was null');
  await act(async () => {
    el.click();
  });
}

export async function flush() {
  for (let i = 0; i < 4; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

export interface FetchCall {
  url: string;
  method: string;
  body: unknown;
}

export function stubFetch(routes: Record<string, [number, unknown]>): FetchCall[] {
  const calls: FetchCall[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init);
      const parsed = new URL(req.url, 'http://localhost');
      const full = parsed.pathname + parsed.search;
      const method = req.method.toUpperCase();
      const rawText = await req.text();
      const parsedBody = rawText ? JSON.parse(rawText) : null;
      calls.push({ url: full, method, body: parsedBody });
      const key = `${method} ${full}`;
      const match = routes[key];
      if (!match) {
        return new Response(JSON.stringify({ detail: `Unstubbed ${key}` }), {
          status: 500,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      const [status, data] = match;
      return new Response(data === null ? null : JSON.stringify(data), {
        status,
        headers: data === null ? {} : { 'Content-Type': 'application/json' },
      });
    }),
  );
  return calls;
}
