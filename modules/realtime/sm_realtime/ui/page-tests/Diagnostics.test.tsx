import { Window } from 'happy-dom';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { expect, it, vi } from 'vitest';
import Diagnostics from '../../pages/Diagnostics';
import type { RealtimeStatus } from '../realtime/types';

let realtimeStatus: RealtimeStatus = 'open';

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  usePage: () => ({ props: { csrfToken: 'session-csrf-token' } }),
}));
vi.mock('@simple-module-py/ui/layouts/AdminLayout', () => ({
  AdminLayout: () => null,
}));
vi.mock('../../index', () => ({
  realtimeHeaders: () => ({ 'X-SM-Realtime-Stream': 'sender' }),
  useRealtime: () => ({ status: realtimeStatus }),
}));

const STATS = {
  streams: 1,
  mine: 1,
  by_channel: {},
  transport: 'in-process',
  caps: { per_user: 5, per_tenant: 500, per_ip: 20 },
} as const;

function deferredFetch() {
  let resolve!: (value: { ok: boolean }) => void;
  const fetch = vi.fn(
    () =>
      new Promise<{ ok: boolean }>((done) => {
        resolve = done;
      }),
  );
  return { fetch, resolve: (value: { ok: boolean }) => resolve(value) };
}

async function withDiagnosticsDom(
  fetchImpl: unknown,
  run: (ctx: {
    container: HTMLDivElement;
    root: Root;
    render: (pings: number) => void;
    sendButton: () => HTMLButtonElement;
  }) => Promise<void>,
) {
  realtimeStatus = 'open';
  const window = new Window();
  vi.stubGlobal('window', window);
  vi.stubGlobal('document', window.document);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('fetch', fetchImpl);

  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  const render = (pings: number) =>
    act(() => root.render(<Diagnostics pings={pings} stats={STATS} />));
  const sendButton = () => {
    const button = container.querySelector<HTMLButtonElement>('[data-testid="realtime-send"]');
    expect(button).not.toBeNull();
    return button as HTMLButtonElement;
  };

  try {
    await run({ container, root, render, sendButton });
  } finally {
    act(() => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
  }
}

it('sends a CSRF-protected event and updates the count only when new props arrive', async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ pings: 2 }) });
  await withDiagnosticsDom(fetch, async ({ container, render, sendButton }) => {
    const pings = () => container.querySelector('[data-testid="realtime-pings"]')?.textContent;
    render(1);
    const send = sendButton();
    expect(send.disabled).toBe(false);
    await act(async () => send.click());

    expect(fetch).toHaveBeenCalledWith('/api/realtime/test', {
      method: 'POST',
      headers: { 'X-CSRF-Token': 'session-csrf-token', 'X-SM-Realtime-Stream': 'sender' },
    });
    expect(pings()).toBe('1');
    render(2);
    expect(pings()).toBe('2');
  });
});

it('preserves keyboard focus on the Send button across send and partial reload', async () => {
  const { fetch, resolve } = deferredFetch();
  await withDiagnosticsDom(fetch, async ({ render, sendButton }) => {
    render(1);
    const send = sendButton();
    send.focus();
    expect(document.activeElement).toBe(send);

    act(() => send.click());
    expect(send.disabled).toBe(true);
    // Simulate the browser dropping focus to body when a focused button becomes disabled.
    document.body.focus();
    expect(document.activeElement).toBe(document.body);

    await act(async () => {
      resolve({ ok: true });
      await Promise.resolve();
    });
    expect(send.disabled).toBe(false);
    expect(document.activeElement).toBe(send);

    // Partial reload updates props without losing focus.
    render(2);
    expect(document.activeElement).toBe(send);
  });
});

it('restores keyboard focus when the stream reconnects after Send finishes', async () => {
  const { fetch, resolve } = deferredFetch();
  await withDiagnosticsDom(fetch, async ({ render, sendButton }) => {
    render(1);
    const send = sendButton();
    send.focus();
    act(() => send.click());
    document.body.focus();

    // Stream drops to connecting before POST completes.
    realtimeStatus = 'connecting';
    render(1);
    await act(async () => {
      resolve({ ok: true });
      await Promise.resolve();
    });
    expect(send.disabled).toBe(true);
    expect(document.activeElement).toBe(document.body);

    // Once the stream reopens, focus returns to the enabled Send button.
    realtimeStatus = 'open';
    render(1);
    expect(send.disabled).toBe(false);
    expect(document.activeElement).toBe(send);
  });
});

it('does not steal focus if the user focused another control while sending', async () => {
  const { fetch, resolve } = deferredFetch();
  await withDiagnosticsDom(fetch, async ({ render, sendButton }) => {
    const other = document.createElement('button');
    document.body.appendChild(other);
    try {
      render(1);
      const send = sendButton();
      send.focus();
      act(() => send.click());
      other.focus();
      expect(document.activeElement).toBe(other);

      await act(async () => {
        resolve({ ok: true });
        await Promise.resolve();
      });
      expect(document.activeElement).toBe(other);
    } finally {
      other.remove();
    }
  });
});

it('does not reclaim focus if the user tabbed to another control and blurred before reconnect', async () => {
  const { fetch, resolve } = deferredFetch();
  await withDiagnosticsDom(fetch, async ({ render, sendButton }) => {
    const other = document.createElement('button');
    document.body.appendChild(other);
    try {
      render(1);
      const send = sendButton();
      send.focus();
      act(() => send.click());

      realtimeStatus = 'connecting';
      render(1);
      other.focus();
      expect(document.activeElement).toBe(other);
      document.body.focus();
      expect(document.activeElement).toBe(document.body);

      await act(async () => {
        resolve({ ok: true });
        await Promise.resolve();
      });
      realtimeStatus = 'open';
      render(1);
      expect(document.activeElement).toBe(document.body);
    } finally {
      other.remove();
    }
  });
});
