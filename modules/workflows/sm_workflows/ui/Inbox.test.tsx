// @vitest-environment happy-dom
import { updateI18n } from '@simple-module-py/i18n';
import { afterEach, describe, expect, it, vi } from 'vitest';
import de from '../locales/de.json';
import type { InboxItem, InboxProps } from './utils/types';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());
vi.mock('@simple-module-py/ui/layouts/AuthenticatedLayout', () => ({
  AuthenticatedLayout: ({ children }: { children: unknown }) => children,
}));

const { button, click, flush, flat, mount, router, setValue, stubFetch } = await import(
  './page-test-support'
);
const { default: Inbox } = await import('../pages/Inbox');

const ITEM: InboxItem = {
  run_id: 'r1',
  initiator_user_id: null,
  initiator_name: null,
  workflow: 'demo.approval',
  version: 1,
  wait: 'approval',
  created_at: '2026-12-04T10:00:00+00:00',
  expires_at: '2026-12-07T10:00:00+00:00',
  binding: { user: false, role: 'admin' },
};
const URL_ = '/api/workflows/inbox/r1/approval/resume';

function props(overrides: Partial<InboxProps> = {}): InboxProps {
  return { items: [ITEM], page: 1, pages: 1, total: 1, can: { view: true }, ...overrides };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  updateI18n({ locale: 'en', messages: {} });
  document.body.innerHTML = '';
});

describe('Inbox', () => {
  it('lists each wait with its binding and a link to the run', async () => {
    const other: InboxItem = {
      ...ITEM,
      run_id: 'r2',
      wait: 'mine',
      expires_at: null,
      binding: { user: true, role: null },
    };
    const view = await mount(<Inbox {...props({ items: [ITEM, other], total: 2 })} />);
    const text = view.host.textContent ?? '';
    expect(text).toContain('demo.approval');
    expect(text).toContain('Role admin');
    expect(text).toContain('You');
    expect(text).toContain('No deadline');
    expect(view.host.querySelector('a[href="/admin/workflows/r1"]')).not.toBeNull();
    expect(view.host.querySelectorAll('textarea')).toHaveLength(2);
    view.unmount();
  });

  it('has no "View run" link without workflows.view', async () => {
    const view = await mount(<Inbox {...props({ can: { view: false } })} />);
    expect(view.host.querySelector('a[href="/admin/workflows/r1"]')).toBeNull();
    view.unmount();
  });

  it('shows the empty state', async () => {
    const view = await mount(<Inbox {...props({ items: [], total: 0 })} />);
    expect(view.host.textContent).toContain('Nothing is waiting for you.');
    expect(view.host.querySelector('textarea')).toBeNull();
    view.unmount();
  });

  it('posts the answer, says delivered and reloads only the list props', async () => {
    const calls = stubFetch({ [`POST ${URL_}`]: [200, { result: 'delivered' }] });
    const view = await mount(<Inbox {...props()} />);
    const note = view.host.querySelector('textarea');
    if (!note) throw new Error('no note field');
    await setValue(note, '  fine ');
    await click(button('Approve', view.host));
    await flush();
    expect(calls).toEqual([{ url: URL_, method: 'POST', body: { approved: true, note: 'fine' } }]);
    expect(view.host.querySelector('[role="status"]')?.textContent).toContain(
      'Your answer was delivered.',
    );
    expect(router.reload).toHaveBeenCalledWith({ only: ['items', 'page', 'pages', 'total'] });
    view.unmount();
  });

  it('rejects with approved=false and reports a closed wait', async () => {
    const calls = stubFetch({ [`POST ${URL_}`]: [200, { result: 'not_found' }] });
    const view = await mount(<Inbox {...props()} />);
    await click(button('Reject', view.host));
    await flush();
    expect(calls[0]?.body).toEqual({ approved: false });
    expect(view.host.querySelector('[role="alert"]')?.textContent).toContain('no longer open');
    view.unmount();
  });

  it('shows a failure', async () => {
    stubFetch({ [`POST ${URL_}`]: [500, { detail: 'boom' }] });
    const view = await mount(<Inbox {...props()} />);
    await click(button('Approve', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')).not.toBeNull();
    expect(router.reload).not.toHaveBeenCalled();
    view.unmount();
  });

  it('shows who started each run', async () => {
    const named: InboxItem = { ...ITEM, initiator_name: 'Ada', initiator_user_id: 'u-1' };
    const byId: InboxItem = { ...ITEM, run_id: 'r2', wait: 'b', initiator_user_id: 'u-2' };
    const system: InboxItem = { ...ITEM, run_id: 'r3', wait: 'c' };
    const view = await mount(<Inbox {...props({ items: [named, byId, system], total: 3 })} />);
    const text = view.host.textContent ?? '';
    expect(text).toContain('Started by Ada');
    expect(text).toContain('Started by u-2');
    expect(text).toContain('Started by System');
    view.unmount();
  });

  it('says the note is too long on a 422', async () => {
    stubFetch({ [`POST ${URL_}`]: [422, { detail: 'too long' }] });
    const view = await mount(<Inbox {...props()} />);
    expect(view.host.textContent).toContain('0 / 2000');
    await click(button('Approve', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')?.textContent).toContain('2000 characters');
    view.unmount();
  });

  it('shows a refused answer error inline in the failing row', async () => {
    const second: InboxItem = { ...ITEM, run_id: 'r2', wait: 'second' };
    stubFetch({
      'POST /api/workflows/inbox/r2/second/resume': [422, { detail: 'too long' }],
    });
    const view = await mount(<Inbox {...props({ items: [ITEM, second], total: 2 })} />);
    const rows = view.host.querySelectorAll('tbody tr');
    expect(rows).toHaveLength(2);
    await click(button('Approve', rows[1]));
    await flush();
    expect(rows[0]?.querySelector('[role="alert"]')).toBeNull();
    expect(rows[1]?.querySelector('[role="alert"]')?.textContent).toContain('2000 characters');
    expect(view.host.querySelectorAll('[role="alert"]')).toHaveLength(1);
    view.unmount();
  });

  it('clears stale row errors and ignores in-flight failures after a list refresh', async () => {
    let resolveFetch!: (res: Response) => void;
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            resolveFetch = resolve;
          }),
      ),
    );
    const view = await mount(<Inbox {...props()} />);
    await click(button('Approve', view.host));
    // Server delivers a refreshed items snapshot while the previous POST is still in flight.
    await view.rerender(<Inbox {...props({ items: [{ ...ITEM }] })} />);
    resolveFetch(
      new Response(JSON.stringify({ detail: 'too long' }), {
        status: 422,
        headers: { 'content-type': 'application/json' },
      }),
    );
    await flush();
    expect(view.host.querySelector('[role="alert"]')).toBeNull();
    view.unmount();
  });

  it('clears an already-visible row error when the list refreshes with the same row', async () => {
    stubFetch({
      [`POST /api/workflows/inbox/${ITEM.run_id}/${ITEM.wait}/resume`]: [
        422,
        { detail: 'too long' },
      ],
    });
    const view = await mount(<Inbox {...props()} />);
    await click(button('Approve', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')?.textContent).toContain('2000 characters');

    await view.rerender(<Inbox {...props({ items: [{ ...ITEM }] })} />);
    expect(view.host.querySelector('[role="alert"]')).toBeNull();
    view.unmount();
  });

  it('pages through the list', async () => {
    const view = await mount(<Inbox {...props({ page: 2, pages: 3, total: 60 })} />);
    expect(view.host.textContent).toContain('Page 2 of 3 (60 waiting)');
    await click(button('Next', view.host));
    expect(router.get).toHaveBeenCalledWith(
      '/admin/workflows/inbox',
      { page: '3' },
      { preserveScroll: true },
    );
    await click(button('Previous', view.host));
    expect(router.get).toHaveBeenLastCalledWith(
      '/admin/workflows/inbox',
      { page: '1' },
      { preserveScroll: true },
    );
    view.unmount();
  });

  it('speaks German', async () => {
    updateI18n({ locale: 'de', messages: flat(de, 'workflows') });
    const view = await mount(<Inbox {...props()} />);
    expect(view.host.textContent).toContain('Meine Freigaben');
    expect(button('Genehmigen', view.host)).not.toBeNull();
    view.unmount();
  });
});
