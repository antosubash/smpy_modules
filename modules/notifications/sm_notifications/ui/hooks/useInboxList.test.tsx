// @vitest-environment happy-dom
import { act, useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { note, inboxProps as props, resetInboxTest } from '../inbox-test-support';
import type { InboxProps } from '../utils/types';

vi.mock('@inertiajs/react', async () => (await import('../page-test-support')).inertiaMock());
vi.mock('@simple-module-py/ui/layouts/AuthenticatedLayout', () => ({
  AuthenticatedLayout: ({ children }: { children: unknown }) => children,
}));
vi.mock('@simple-module-py/realtime', () => ({ useRealtime: vi.fn() }));
vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { error: vi.fn() }) }));

const { button, click, flush, mount, stubFetch } = await import('../page-test-support');
const { default: Inbox } = await import('../../pages/Inbox');

const harness = { push: (_next: InboxProps) => {} };

function Harness() {
  const [current, setCurrent] = useState(props());
  harness.push = setCurrent;
  return <Inbox {...current} />;
}

afterEach(resetInboxTest);

describe('useInboxList live reload pagination', () => {
  it('keeps loaded All pages when a live reload overlaps', async () => {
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
    await act(async () =>
      harness.push(
        props({ notifications: { items: [note('new'), note('a')], next_cursor: 'c0' }, unread: 3 }),
      ),
    );
    await flush();
    const titles = Array.from(view.host.querySelectorAll('li')).map((li) => li.textContent ?? '');
    for (const expected of ['Title new', 'Title a', 'Title b', 'Title c', 'Title d']) {
      expect(titles.some((t) => t.includes(expected))).toBe(true);
    }
    expect(button('Load more', view.host)).not.toBeNull();
    view.unmount();
  });

  it('resets All pagination when a live reload has no overlap', async () => {
    stubFetch({
      'GET /api/notifications?cursor=c1': [
        200,
        { items: [note('c'), note('d')], next_cursor: 'c2' },
      ],
      'GET /api/notifications?cursor=c_n2': [
        200,
        { items: [note('n3'), note('a')], next_cursor: 'c1' },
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
    await act(async () =>
      harness.push(
        props({
          notifications: { items: [note('n1'), note('n2')], next_cursor: 'c_n2' },
          unread: 5,
        }),
      ),
    );
    await flush();
    expect(view.host.textContent).toContain('Title n1');
    expect(view.host.textContent).not.toContain('Title c');
    await click(button('Load more', view.host));
    await flush();
    expect(view.host.textContent).toContain('Title n3');
    expect(view.host.textContent).toContain('Title a');
    view.unmount();
  });

  it('revalidates loaded Unread pages on live reload, dropping items marked read elsewhere', async () => {
    stubFetch({
      'GET /api/notifications?unread=true': [
        200,
        { items: [note('a'), note('b')], next_cursor: 'u1' },
      ],
      'GET /api/notifications?unread=true&cursor=u1': [
        200,
        { items: [note('c'), note('d')], next_cursor: 'u2' },
      ],
    });
    const view = await mount(<Harness />);
    await click(button('Unread', view.host));
    await flush();
    await click(button('Load more', view.host));
    await flush();
    stubFetch({
      'GET /api/notifications?unread=true': [
        200,
        { items: [note('new'), note('a')], next_cursor: 'u0' },
      ],
      'GET /api/notifications?unread=true&cursor=u0': [
        200,
        { items: [note('b'), note('c')], next_cursor: 'u2' },
      ],
    });
    await act(async () =>
      harness.push(
        props({ notifications: { items: [note('new'), note('a')], next_cursor: 'c0' }, unread: 4 }),
      ),
    );
    await flush();
    const titles = Array.from(view.host.querySelectorAll('li')).map((li) => li.textContent ?? '');
    for (const expected of ['Title new', 'Title a', 'Title b', 'Title c']) {
      expect(titles.some((t) => t.includes(expected))).toBe(true);
    }
    expect(titles.some((t) => t.includes('Title d'))).toBe(false);
    expect(button('Load more', view.host)).not.toBeNull();
    view.unmount();
  });

  it('discards cached tail when Unread live reload returns an authoritative empty page', async () => {
    stubFetch({
      'GET /api/notifications?unread=true': [
        200,
        { items: [note('a'), note('b')], next_cursor: 'u1' },
      ],
      'GET /api/notifications?unread=true&cursor=u1': [
        200,
        { items: [note('c'), note('d')], next_cursor: 'u2' },
      ],
    });
    const view = await mount(<Harness />);
    await click(button('Unread', view.host));
    await flush();
    await click(button('Load more', view.host));
    await flush();
    stubFetch({
      'GET /api/notifications?unread=true': [200, { items: [], next_cursor: null }],
    });
    await act(async () =>
      harness.push(props({ notifications: { items: [], next_cursor: null }, unread: 0 })),
    );
    await flush();
    expect(view.host.querySelectorAll('li')).toHaveLength(0);
    expect(button('Load more', view.host)).toBeNull();
    view.unmount();
  });

  it('does not mix All items into Unread when a live reload lands mid-tab-switch', async () => {
    let resolveFirstUnread: (r: Response) => void = () => {};
    const firstUnread = new Promise<Response>((resolve) => {
      resolveFirstUnread = resolve;
    });
    let calls = 0;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL((input as Request).url);
        if (url.search === '?cursor=c1') {
          return Response.json({
            items: [note('read-old', { read_at: '2026-01-01T00:00:00Z' })],
            next_cursor: 'c2',
          });
        }
        calls += 1;
        if (calls === 1) return firstUnread;
        return Response.json({ items: [note('a')], next_cursor: 'u-only' });
      }),
    );
    const view = await mount(<Harness />);
    await act(async () =>
      harness.push(
        props({ notifications: { items: [note('a'), note('b')], next_cursor: 'c1' }, unread: 1 }),
      ),
    );
    await click(button('Load more', view.host));
    await flush();
    await click(button('Unread', view.host));
    await act(async () =>
      harness.push(
        props({ notifications: { items: [note('a'), note('b')], next_cursor: 'c1' }, unread: 1 }),
      ),
    );
    resolveFirstUnread(Response.json({ items: [note('stale')], next_cursor: 'old' }));
    await flush();
    expect(view.host.textContent).toContain('Title a');
    expect(view.host.textContent).not.toContain('Title read-old');
    expect(view.host.textContent).not.toContain('Title stale');
    view.unmount();
  });

  it('retries a failed multi-page Unread refresh atomically from page 1', async () => {
    stubFetch({
      'GET /api/notifications?unread=true': [
        200,
        { items: [note('a'), note('b')], next_cursor: 'u1' },
      ],
      'GET /api/notifications?unread=true&cursor=u1': [
        200,
        { items: [note('c'), note('d')], next_cursor: 'u2' },
      ],
    });
    const view = await mount(<Harness />);
    await click(button('Unread', view.host));
    await flush();
    await click(button('Load more', view.host));
    await flush();
    stubFetch({
      'GET /api/notifications?unread=true': [
        200,
        { items: [note('new'), note('a')], next_cursor: 'u0' },
      ],
      'GET /api/notifications?unread=true&cursor=u0': [500, { detail: 'boom' }],
    });
    await act(async () =>
      harness.push(
        props({ notifications: { items: [note('new'), note('a')], next_cursor: 'c0' }, unread: 4 }),
      ),
    );
    await flush();
    const beforeRetry = Array.from(view.host.querySelectorAll('li')).map(
      (li) => li.textContent ?? '',
    );
    for (const expected of ['Title a', 'Title b', 'Title c', 'Title d']) {
      expect(beforeRetry.some((t) => t.includes(expected))).toBe(true);
    }
    const retryCalls = stubFetch({
      'GET /api/notifications?unread=true': [
        200,
        { items: [note('newer'), note('a')], next_cursor: 'u0' },
      ],
      'GET /api/notifications?unread=true&cursor=u0': [
        200,
        { items: [note('b'), note('c')], next_cursor: 'u2' },
      ],
    });
    await click(button('Retry', view.host));
    await flush();
    expect(retryCalls.map((c) => c.url)).toEqual([
      '/api/notifications?unread=true',
      '/api/notifications?unread=true&cursor=u0',
    ]);
    const titles = Array.from(view.host.querySelectorAll('li')).map((li) => li.textContent ?? '');
    expect(titles).toHaveLength(4);
    for (const expected of ['Title newer', 'Title a', 'Title b', 'Title c']) {
      expect(titles.some((t) => t.includes(expected))).toBe(true);
    }
    expect(titles.some((t) => t.includes('Title d'))).toBe(false);
    view.unmount();
  });
});
