// @vitest-environment happy-dom
import { updateI18n } from '@simple-module-py/i18n';
import { act, useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import de from '../locales/de.json';
import { note, inboxProps as props, resetInboxTest } from './inbox-test-support';
import type { InboxProps } from './utils/types';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());
vi.mock('@simple-module-py/ui/layouts/AuthenticatedLayout', () => ({
  AuthenticatedLayout: ({ children }: { children: unknown }) => children,
}));
vi.mock('@simple-module-py/realtime', () => ({ useRealtime: vi.fn() }));
vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { error: vi.fn() }) }));

const { button, click, flush, mount, router, stubFetch } = await import('./page-test-support');
const { useRealtime } = await import('@simple-module-py/realtime');
const { default: Inbox } = await import('../pages/Inbox');

function flat(node: Record<string, unknown>, prefix: string, out: Record<string, string> = {}) {
  for (const [name, value] of Object.entries(node)) {
    if (typeof value === 'string') out[`${prefix}.${name}`] = value;
    else flat(value as Record<string, unknown>, `${prefix}.${name}`, out);
  }
  return out;
}

const harness = { push: (_next: InboxProps) => {} };

function Harness() {
  const [current, setCurrent] = useState(props());
  harness.push = setCurrent;
  return <Inbox {...current} />;
}

afterEach(resetInboxTest);

describe('Inbox', () => {
  it('renders an item without a body as its title alone', async () => {
    const items = [note('a', { body: null })];
    const view = await mount(<Inbox {...props({ notifications: { items, next_cursor: null } })} />);
    const row = view.host.querySelector('[data-item="a"]');
    expect(row?.textContent).toContain('Title a');
    expect(row?.textContent).not.toContain('null');
    expect(row?.querySelectorAll('.whitespace-pre-line')).toHaveLength(0);
    view.unmount();
  });

  it('renders items as text with the unread count in the heading', async () => {
    const view = await mount(<Inbox {...props()} />);
    const text = view.host.textContent ?? '';
    expect(text).toContain('Notifications (2 unread)');
    expect(text).toContain('Title a');
    expect(text).toContain('Body b');
    expect(view.host.querySelectorAll('[data-unread="true"]')).toHaveLength(2);
    view.unmount();
  });

  it('marks read on click, then visits the link', async () => {
    const calls = stubFetch({ 'POST /api/notifications/a/read': [204, null] });
    const view = await mount(<Inbox {...props()} />);
    await click(view.host.querySelector('[data-item="a"]'));
    await flush();
    expect(calls).toEqual([{ url: '/api/notifications/a/read', method: 'POST', body: null }]);
    expect(router.visit).toHaveBeenCalledWith('/orders/1');
    // Back restores cached props, so the page props are refreshed before navigating.
    expect(router.reload).toHaveBeenCalledWith(
      expect.objectContaining({ only: ['unread', 'notifications'] }),
    );
    expect(router.reload.mock.invocationCallOrder[0]).toBeLessThan(
      router.visit.mock.invocationCallOrder[0] ?? 0,
    );
    expect(view.host.querySelector('[data-item="a"]')?.getAttribute('data-unread')).toBe('false');
    view.unmount();
  });

  it('visits a same-origin absolute link by its path', async () => {
    stubFetch({ 'POST /api/notifications/a/read': [204, null] });
    const link = `${window.location.origin}/orders/2?x=1#top`;
    const first = { items: [note('a', { link })], next_cursor: null };
    const view = await mount(<Inbox {...props({ notifications: first })} />);
    await click(view.host.querySelector('[data-item="a"]'));
    await flush();
    expect(router.visit).toHaveBeenCalledWith('/orders/2?x=1#top');
    view.unmount();
  });

  it('navigates away for a link on another origin', async () => {
    stubFetch({ 'POST /api/notifications/a/read': [204, null] });
    const assign = vi.spyOn(window.location, 'assign').mockImplementation(() => {});
    const first = { items: [note('a', { link: 'https://other.example/x' })], next_cursor: null };
    const view = await mount(<Inbox {...props({ notifications: first })} />);
    await click(view.host.querySelector('[data-item="a"]'));
    await flush();
    expect(assign).toHaveBeenCalledWith('https://other.example/x');
    expect(router.visit).not.toHaveBeenCalled();
    assign.mockRestore();
    view.unmount();
  });

  it('does not visit anything for an item without a link', async () => {
    stubFetch({ 'POST /api/notifications/b/read': [204, null] });
    const view = await mount(<Inbox {...props()} />);
    await click(view.host.querySelector('[data-item="b"]'));
    await flush();
    expect(router.visit).not.toHaveBeenCalled();
    view.unmount();
  });

  it('asks for unread only when the Unread tab is chosen', async () => {
    const calls = stubFetch({
      'GET /api/notifications?unread=true': [200, { items: [note('c')], next_cursor: null }],
    });
    const view = await mount(<Inbox {...props()} />);
    await click(button('Unread', view.host));
    await flush();
    expect(calls[0]?.url).toBe('/api/notifications?unread=true');
    expect(view.host.textContent).toContain('Title c');
    expect(view.host.textContent).not.toContain('Title a');
    view.unmount();
  });

  it('keeps an item read after switching to Unread and back to All', async () => {
    const calls = stubFetch({
      'POST /api/notifications/b/read': [204, null],
      'GET /api/notifications?unread=true': [200, { items: [note('a')], next_cursor: null }],
      'GET /api/notifications': [
        200,
        { items: [note('a'), note('b', { read_at: new Date().toISOString() })], next_cursor: null },
      ],
    });
    const view = await mount(<Inbox {...props()} />);
    await click(view.host.querySelector('[data-item="b"]'));
    await flush();
    await click(button('Unread', view.host));
    await flush();
    await click(button('All', view.host));
    await flush();
    expect(calls.at(-1)?.url).toBe('/api/notifications');
    expect(view.host.querySelector('[data-item="b"]')?.getAttribute('data-unread')).toBe('false');
    view.unmount();
  });

  it('loads the next page with the cursor', async () => {
    const calls = stubFetch({
      'GET /api/notifications?cursor=abc%3D': [200, { items: [note('d')], next_cursor: null }],
    });
    const first = { items: [note('a')], next_cursor: 'abc=' };
    const view = await mount(<Inbox {...props({ notifications: first })} />);
    await click(button('Load more', view.host));
    await flush();
    expect(calls[0]?.url).toBe('/api/notifications?cursor=abc%3D');
    expect(view.host.textContent).toContain('Title d');
    expect(button('Load more', view.host)).toBeNull();
    view.unmount();
  });

  it('marks everything read', async () => {
    const calls = stubFetch({ 'POST /api/notifications/read-all': [200, { updated: 2 }] });
    const view = await mount(<Inbox {...props()} />);
    await click(button('Mark all read', view.host));
    await flush();
    expect(calls[0]?.url).toBe('/api/notifications/read-all');
    expect(router.reload).toHaveBeenCalledWith({ only: ['unread'] });
    expect(view.host.querySelectorAll('[data-unread="true"]')).toHaveLength(0);
    view.unmount();
  });

  it('shows the empty state', async () => {
    const view = await mount(
      <Inbox {...props({ notifications: { items: [], next_cursor: null }, unread: 0 })} />,
    );
    expect(view.host.textContent).toContain('You have no notifications.');
    view.unmount();
  });

  it('listens on the user channel and reloads only the notifications prop', async () => {
    const view = await mount(<Inbox {...props()} />);
    expect(useRealtime).toHaveBeenCalledWith(
      expect.objectContaining({ channel: 'notifications', key: 'u-1', only: ['notifications'] }),
    );
    const options = vi.mocked(useRealtime).mock.calls[0]?.[0];
    options?.onEvent?.({} as never);
    expect(router.reload).toHaveBeenCalledWith({ only: ['unread'] });
    view.unmount();
  });

  it('renders German', async () => {
    updateI18n({ locale: 'de', messages: flat(de, 'notifications') });
    const view = await mount(<Inbox {...props()} />);
    expect(view.host.textContent).toContain('Benachrichtigungen (2 ungelesen)');
    expect(button('Alle als gelesen markieren', view.host)).not.toBeNull();
    view.unmount();
  });

  it('refreshes the Unread tab when a live reload brings a new first page', async () => {
    let unreadItems = [note('c')];
    const calls = stubFetch({});
    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = new URL((input as Request).url);
      calls.push({ url: url.pathname + url.search, method: 'GET', body: null });
      return Response.json({ items: unreadItems, next_cursor: null });
    });
    const view = await mount(<Harness />);
    await click(button('Unread', view.host));
    await flush();
    expect(view.host.textContent).toContain('Title c');
    unreadItems = [note('n'), note('c')];
    await act(async () => harness.push(props({ unread: 3 })));
    await flush();
    expect(calls.at(-1)?.url).toBe('/api/notifications?unread=true');
    expect(view.host.textContent).toContain('Title n');
    view.unmount();
  });

  it('shows relative times in the active language', async () => {
    updateI18n({ locale: 'de', messages: flat(de, 'notifications') });
    const created = new Date(Date.now() - 5 * 60_000).toISOString();
    const first = { items: [note('a', { created_at: created })], next_cursor: null };
    const view = await mount(<Inbox {...props({ notifications: first })} />);
    expect(view.host.querySelector('time')?.textContent).toMatch(/vor 5 Minuten/);
    view.unmount();
  });

  it('disables Mark all read while the request is pending and when nothing is unread', async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const calls = stubFetch({});
    vi.mocked(fetch).mockImplementation(async (input) => {
      calls.push({ url: new URL((input as Request).url).pathname, method: 'POST', body: null });
      await gate;
      return Response.json({ updated: 2 });
    });
    const view = await mount(<Inbox {...props()} />);
    const mark = () => button('Mark all read', view.host);
    await click(mark());
    await click(mark());
    await click(mark());
    expect(mark()?.disabled).toBe(true);
    expect(mark()?.getAttribute('aria-busy')).toBe('true');
    release();
    await flush();
    expect(calls).toHaveLength(1);
    view.unmount();
    const empty = await mount(
      <Inbox {...props({ notifications: { items: [], next_cursor: null }, unread: 0 })} />,
    );
    expect(button('Mark all read', empty.host)?.disabled).toBe(true);
    empty.unmount();
  });

  it('keeps loaded pages when a live reload arrives', async () => {
    stubFetch({
      'GET /api/notifications?cursor=c1': [
        200,
        { items: [note('c'), note('d')], next_cursor: 'c2' },
      ],
    });
    const view = await mount(<Harness />);
    await act(async () =>
      harness.push(
        props({ notifications: { items: [note('a'), note('b')], next_cursor: 'c1' }, unread: 2 }),
      ),
    );
    await click(button('Load more', view.host));
    await flush();
    expect(view.host.textContent).toContain('Title d');
    const refreshed = { items: [note('new'), note('a')], next_cursor: 'c0' };
    await act(async () => harness.push(props({ notifications: refreshed, unread: 3 })));
    await flush();
    const titles = Array.from(view.host.querySelectorAll('li')).map((li) => li.textContent ?? '');
    expect(titles.some((t) => t.includes('Title new'))).toBe(true);
    expect(titles.some((t) => t.includes('Title a'))).toBe(true);
    expect(titles.some((t) => t.includes('Title c'))).toBe(true);
    expect(titles.some((t) => t.includes('Title d'))).toBe(true);
    expect(button('Load more', view.host)).not.toBeNull();
    view.unmount();
  });
});
