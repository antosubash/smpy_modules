import { Window } from 'happy-dom';
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { expect, it, vi } from 'vitest';
import Diagnostics from '../../pages/Diagnostics';

vi.mock('@inertiajs/react', () => ({
  Head: () => null,
  usePage: () => ({ props: { csrfToken: 'session-csrf-token' } }),
}));
vi.mock('@simple-module-py/ui/layouts/AdminLayout', () => ({
  AdminLayout: () => null,
}));
vi.mock('../../index', () => ({
  realtimeHeaders: () => ({ 'X-SM-Realtime-Stream': 'sender' }),
  useRealtime: () => ({ status: 'open' }),
}));

it('sends a CSRF-protected event and updates the count only when new props arrive', async () => {
  const window = new Window();
  vi.stubGlobal('window', window);
  vi.stubGlobal('document', window.document);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ pings: 2 }) });
  vi.stubGlobal('fetch', fetch);

  const stats = {
    streams: 1,
    mine: 1,
    by_channel: {},
    transport: 'in-process',
    caps: { per_user: 5, per_tenant: 500, per_ip: 20 },
  } as const;
  const container = document.createElement('div');
  const root = createRoot(container);
  const pings = () => container.querySelector('[data-testid="realtime-pings"]')?.textContent;

  try {
    act(() => root.render(<Diagnostics pings={1} stats={stats} />));
    const send = container.querySelector<HTMLButtonElement>('[data-testid="realtime-send"]');
    expect(send?.disabled).toBe(false);
    await act(async () => send?.click());

    expect(fetch).toHaveBeenCalledWith('/api/realtime/test', {
      method: 'POST',
      headers: { 'X-CSRF-Token': 'session-csrf-token', 'X-SM-Realtime-Stream': 'sender' },
    });
    expect(pings()).toBe('1');
    act(() => root.render(<Diagnostics pings={2} stats={stats} />));
    expect(pings()).toBe('2');
  } finally {
    act(() => root.unmount());
    vi.unstubAllGlobals();
  }
});

it('preserves keyboard focus on the Send button across send and partial reload', async () => {
  const window = new Window();
  vi.stubGlobal('window', window);
  vi.stubGlobal('document', window.document);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);

  let resolveFetch!: (value: { ok: boolean }) => void;
  const fetch = vi.fn(
    () =>
      new Promise<{ ok: boolean }>((resolve) => {
        resolveFetch = resolve;
      }),
  );
  vi.stubGlobal('fetch', fetch);

  const stats = {
    streams: 1,
    mine: 1,
    by_channel: {},
    transport: 'in-process',
    caps: { per_user: 5, per_tenant: 500, per_ip: 20 },
  } as const;
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);

  try {
    act(() => root.render(<Diagnostics pings={1} stats={stats} />));
    const send = container.querySelector<HTMLButtonElement>('[data-testid="realtime-send"]');
    expect(send).not.toBeNull();
    send?.focus();
    expect(document.activeElement).toBe(send);

    act(() => send?.click());
    expect(send?.disabled).toBe(true);
    // Simulate the browser dropping focus to body when a focused button becomes disabled.
    document.body.focus();
    expect(document.activeElement).toBe(document.body);

    await act(async () => {
      resolveFetch({ ok: true });
      await Promise.resolve();
    });
    expect(send?.disabled).toBe(false);
    expect(document.activeElement).toBe(send);

    // Partial reload updates props without losing focus.
    act(() => root.render(<Diagnostics pings={2} stats={stats} />));
    expect(document.activeElement).toBe(send);
  } finally {
    act(() => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
  }
});

it('does not steal focus if the user focused another control while sending', async () => {
  const window = new Window();
  vi.stubGlobal('window', window);
  vi.stubGlobal('document', window.document);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);

  let resolveFetch!: (value: { ok: boolean }) => void;
  const fetch = vi.fn(
    () =>
      new Promise<{ ok: boolean }>((resolve) => {
        resolveFetch = resolve;
      }),
  );
  vi.stubGlobal('fetch', fetch);

  const stats = {
    streams: 1,
    mine: 1,
    by_channel: {},
    transport: 'in-process',
    caps: { per_user: 5, per_tenant: 500, per_ip: 20 },
  } as const;
  const container = document.createElement('div');
  const other = document.createElement('button');
  document.body.append(container, other);
  const root = createRoot(container);

  try {
    act(() => root.render(<Diagnostics pings={1} stats={stats} />));
    const send = container.querySelector<HTMLButtonElement>('[data-testid="realtime-send"]');
    send?.focus();
    act(() => send?.click());
    other.focus();
    expect(document.activeElement).toBe(other);

    await act(async () => {
      resolveFetch({ ok: true });
      await Promise.resolve();
    });
    expect(document.activeElement).toBe(other);
  } finally {
    act(() => root.unmount());
    container.remove();
    other.remove();
    vi.unstubAllGlobals();
  }
});
