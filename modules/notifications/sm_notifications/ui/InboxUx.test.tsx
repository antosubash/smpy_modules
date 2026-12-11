// @vitest-environment happy-dom
import { act } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { note, inboxProps as props, resetInboxTest } from './inbox-test-support';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());
vi.mock('@simple-module-py/ui/layouts/AuthenticatedLayout', () => ({
  AuthenticatedLayout: ({ children }: { children: unknown }) => children,
}));
vi.mock('@simple-module-py/realtime', () => ({ useRealtime: vi.fn() }));
vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { error: vi.fn() }) }));

const { button, click, flush, mount, router, stubFetch } = await import('./page-test-support');
const { default: Inbox } = await import('../pages/Inbox');

afterEach(resetInboxTest);

describe('Inbox UX', () => {
  it('immediately clears the Unread tab when Mark all read succeeds before reconciliation finishes', async () => {
    let unreadCalls = 0;
    let releaseReconcile = () => {};
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: Request) => {
        const url = new URL(input.url);
        const key = `${input.method} ${url.pathname}${url.search}`;
        if (key === 'POST /api/notifications/read-all') {
          return Response.json({ updated: 1 });
        }
        if (key === 'GET /api/notifications?unread=true') {
          unreadCalls += 1;
          if (unreadCalls === 1) {
            return Response.json({ items: [note('c')], next_cursor: 'cur-1' });
          }
          await new Promise<void>((resolve) => {
            releaseReconcile = resolve;
          });
          return Response.json({ items: [], next_cursor: null });
        }
        return Response.json({ detail: 'unexpected' }, { status: 500 });
      }),
    );
    const view = await mount(<Inbox {...props()} />);
    await click(button('Unread', view.host));
    await flush();
    expect(view.host.textContent).toContain('Title c');
    expect(button('Load more', view.host)).not.toBeNull();

    await click(button('Mark all read', view.host));
    await flush();
    // Stale rows and pagination disappear immediately while reconciliation GET is still pending.
    expect(view.host.textContent).not.toContain('Title c');
    expect(button('Load more', view.host)).toBeNull();

    releaseReconcile();
    await flush();
    expect(view.host.textContent).toContain('Nothing unread.');
    view.unmount();
  });

  it('reconciles Unread after Mark all read so newly arrived notifications stay visible', async () => {
    stubFetch({
      'GET /api/notifications?unread=true': [
        [200, { items: [note('c')], next_cursor: null }],
        [200, { items: [note('fresh')], next_cursor: null }],
      ],
      'POST /api/notifications/read-all': [200, { updated: 1 }],
    });
    const view = await mount(<Inbox {...props()} />);
    await click(button('Unread', view.host));
    await flush();
    expect(view.host.textContent).toContain('Title c');

    await click(button('Mark all read', view.host));
    await flush();
    expect(view.host.textContent).not.toContain('Title c');
    expect(view.host.textContent).toContain('Title fresh');
    expect(view.host.textContent).not.toContain('Nothing unread.');
    view.unmount();
  });

  it('clears a stale load error when Mark all read succeeds on the Unread tab', async () => {
    stubFetch({
      'GET /api/notifications?unread=true': [
        [500, { detail: 'boom' }],
        [200, { items: [], next_cursor: null }],
      ],
      'POST /api/notifications/read-all': [200, { updated: 1 }],
    });
    const view = await mount(<Inbox {...props()} />);
    await click(button('Unread', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')).not.toBeNull();

    await click(button('Mark all read', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')).toBeNull();
    expect(view.host.textContent).toContain('Nothing unread.');
    view.unmount();
  });

  it('hides the empty message on reconciliation failure and lets Retry recover without switching tabs', async () => {
    stubFetch({
      'GET /api/notifications?unread=true': [
        [200, { items: [note('c')], next_cursor: null }],
        [500, { detail: 'boom' }],
        [200, { items: [note('recovered')], next_cursor: null }],
      ],
      'POST /api/notifications/read-all': [200, { updated: 1 }],
    });
    const view = await mount(<Inbox {...props()} />);
    await click(button('Unread', view.host));
    await flush();
    expect(view.host.textContent).toContain('Title c');

    await click(button('Mark all read', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')).not.toBeNull();
    expect(view.host.textContent).not.toContain('Nothing unread.');

    await click(button('Retry', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')).toBeNull();
    expect(view.host.textContent).toContain('Title recovered');
    view.unmount();
  });

  it('retries a failed Load more cursor request without discarding already loaded pages', async () => {
    const calls = stubFetch({
      'GET /api/notifications?cursor=c1': [200, { items: [note('p2')], next_cursor: 'c2' }],
      'GET /api/notifications?cursor=c2': [
        [500, { detail: 'boom' }],
        [200, { items: [note('p3')], next_cursor: null }],
      ],
    });
    const view = await mount(
      <Inbox
        {...props({ notifications: { items: [note('p1')], next_cursor: 'c1' }, unread: 3 })}
      />,
    );
    await click(button('Load more', view.host));
    await flush();
    expect(view.host.textContent).toContain('Title p1');
    expect(view.host.textContent).toContain('Title p2');

    await click(button('Load more', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')).not.toBeNull();

    await click(button('Retry', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')).toBeNull();
    expect(view.host.textContent).toContain('Title p1');
    expect(view.host.textContent).toContain('Title p2');
    expect(view.host.textContent).toContain('Title p3');
    expect(calls.filter((c) => c.url === '/api/notifications?cursor=c2')).toHaveLength(2);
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

  it('links tabs to their tabpanel and moves focus and selection with Arrow keys', async () => {
    stubFetch({
      'GET /api/notifications?unread=true': [200, { items: [note('c')], next_cursor: null }],
      'GET /api/notifications': [200, { items: [note('a')], next_cursor: null }],
    });
    const view = await mount(<Inbox {...props()} />);
    const allTab = button('All', view.host);
    const unreadTab = button('Unread', view.host);
    const panel = view.host.querySelector('[role="tabpanel"]');
    expect(panel).not.toBeNull();
    expect(allTab?.getAttribute('aria-controls')).toBe(panel?.id);
    expect(panel?.getAttribute('aria-labelledby')).toBe(allTab?.id);
    expect(allTab?.getAttribute('aria-selected')).toBe('true');
    expect(unreadTab?.getAttribute('aria-selected')).toBe('false');

    await act(async () => {
      allTab?.focus();
    });
    await act(async () => {
      allTab?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    });
    await flush();
    expect(document.activeElement).toBe(unreadTab);
    expect(unreadTab?.getAttribute('aria-selected')).toBe('true');

    await act(async () => {
      unreadTab?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    });
    await flush();
    expect(document.activeElement).toBe(allTab);
    expect(allTab?.getAttribute('aria-selected')).toBe('true');
    view.unmount();
  });
});
