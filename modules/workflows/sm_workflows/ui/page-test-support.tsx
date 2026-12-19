/** Shared harness for surviving workflows UI tests: an Inertia stand-in and a DOM mount. */

import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { vi } from 'vitest';

// `@simple-module-py/ui` is compiled against a global `React`.
(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

export const router = { get: vi.fn(), reload: vi.fn(), visit: vi.fn() };

const remembered = new Map<string, unknown>();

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
