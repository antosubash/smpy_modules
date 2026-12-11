// @vitest-environment happy-dom
import { act } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { InboxProps, NotificationItem } from './utils/types';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());
vi.mock('@simple-module-py/ui/layouts/AuthenticatedLayout', () => ({
  AuthenticatedLayout: ({ children }: { children: unknown }) => children,
}));
vi.mock('@simple-module-py/realtime', () => ({ useRealtime: vi.fn() }));
vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { error: vi.fn() }) }));

const { button, clearRemembered, click, flush, mount, router, stubFetch } = await import(
  './page-test-support'
);
const { default: Inbox } = await import('../pages/Inbox');

const note = (id: string, extra: Partial<NotificationItem> = {}): NotificationItem => ({
  id,
  kind: 'demo.thing',
  title: `Title ${id}`,
  body: `Body ${id}`,
  link: null,
  created_at: new Date().toISOString(),
  read_at: null,
  ...extra,
});

function props(extra: Partial<InboxProps> = {}): InboxProps {
  return {
    notifications: { items: [note('a', { link: '/orders/1' }), note('b')], next_cursor: null },
    unread: 2,
    user_id: 'u-1',
    ...extra,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  clearRemembered();
  document.body.innerHTML = '';
});

describe('Inbox UX', () => {
  it('immediately clears the Unread tab when Mark all read succeeds', async () => {
    stubFetch({
      'GET /api/notifications?unread=true': [200, { items: [note('c')], next_cursor: 'cur-1' }],
      'POST /api/notifications/read-all': [200, { updated: 1 }],
    });
    const view = await mount(<Inbox {...props()} />);
    await click(button('Unread', view.host));
    await flush();
    expect(view.host.textContent).toContain('Title c');
    expect(button('Load more', view.host)).not.toBeNull();

    await click(button('Mark all read', view.host));
    await flush();
    expect(view.host.textContent).not.toContain('Title c');
    expect(view.host.textContent).toContain('Nothing unread.');
    expect(button('Load more', view.host)).toBeNull();
    view.unmount();
  });

  it('remembers the active Unread tab across unmount and remount (Back)', async () => {
    const calls = stubFetch({
      'GET /api/notifications?unread=true': [200, { items: [note('c')], next_cursor: null }],
    });
    const first = await mount(<Inbox {...props()} />);
    await click(button('Unread', first.host));
    await flush();
    expect(button('Unread', first.host)?.getAttribute('aria-selected')).toBe('true');
    first.unmount();

    const second = await mount(<Inbox {...props()} />);
    await flush();
    expect(button('Unread', second.host)?.getAttribute('aria-selected')).toBe('true');
    expect(calls.filter((c) => c.url === '/api/notifications?unread=true')).toHaveLength(2);
    expect(second.host.textContent).toContain('Title c');
    expect(second.host.textContent).not.toContain('Title a');
    second.unmount();
  });

  it('renders linked items as <a> anchors and lets modified clicks open natively', async () => {
    const calls = stubFetch({ 'POST /api/notifications/a/read': [204, null] });
    const view = await mount(<Inbox {...props()} />);
    const linked = view.host.querySelector('[data-item="a"]');
    const unlinked = view.host.querySelector('[data-item="b"]');
    expect(linked?.tagName).toBe('A');
    expect(linked?.getAttribute('href')).toBe('/orders/1');
    expect(unlinked?.tagName).toBe('BUTTON');

    for (const init of [
      { ctrlKey: true },
      { metaKey: true },
      { shiftKey: true },
      { altKey: true },
      { button: 1 },
    ]) {
      const event = new MouseEvent('click', { bubbles: true, cancelable: true, ...init });
      await act(async () => {
        linked?.dispatchEvent(event);
      });
      expect(event.defaultPrevented).toBe(false);
    }
    await flush();
    expect(calls).toHaveLength(0);
    expect(router.visit).not.toHaveBeenCalled();

    const normal = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 });
    await act(async () => {
      linked?.dispatchEvent(normal);
    });
    await flush();
    expect(normal.defaultPrevented).toBe(true);
    expect(calls).toHaveLength(1);
    expect(router.visit).toHaveBeenCalledWith('/orders/1');
    view.unmount();
  });

  it('moves focus and switches tabs with Arrow keys', async () => {
    stubFetch({
      'GET /api/notifications?unread=true': [200, { items: [note('c')], next_cursor: null }],
      'GET /api/notifications': [200, { items: [note('a')], next_cursor: null }],
    });
    const view = await mount(<Inbox {...props()} />);
    const allTab = button('All', view.host);
    const unreadTab = button('Unread', view.host);
    expect(allTab?.tabIndex).toBe(0);
    expect(unreadTab?.tabIndex).toBe(-1);

    allTab?.focus();
    await act(async () => {
      allTab?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    });
    await flush();
    expect(document.activeElement).toBe(unreadTab);
    expect(unreadTab?.getAttribute('aria-selected')).toBe('true');
    expect(unreadTab?.tabIndex).toBe(0);
    expect(allTab?.tabIndex).toBe(-1);

    await act(async () => {
      unreadTab?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    });
    await flush();
    expect(document.activeElement).toBe(allTab);
    expect(allTab?.getAttribute('aria-selected')).toBe('true');
    view.unmount();
  });
});
