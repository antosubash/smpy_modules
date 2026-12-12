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
  it('resets pagination when a live reload has no overlap so intervening items are not skipped', async () => {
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
    expect(view.host.textContent).toContain('Title n2');
    expect(view.host.textContent).not.toContain('Title c');
    await click(button('Load more', view.host));
    await flush();
    expect(view.host.textContent).toContain('Title n3');
    expect(view.host.textContent).toContain('Title a');
    view.unmount();
  });

  it('preserves displaced unread items when Unread live-reloads with overlap', async () => {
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
    });
    await act(async () =>
      harness.push(
        props({ notifications: { items: [note('new'), note('a')], next_cursor: 'c0' }, unread: 5 }),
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

  it('discards cached tail when live reload returns an authoritative empty page', async () => {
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
});
