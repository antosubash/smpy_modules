// @vitest-environment happy-dom
import { updateI18n } from '@simple-module-py/i18n';
import { afterEach, describe, expect, it, vi } from 'vitest';
import de from '../locales/de.json';
import type { InboxItem, InboxProps } from './utils/types';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());
vi.mock('@simple-module-py/ui/layouts/AuthenticatedLayout', () => ({
  AuthenticatedLayout: ({ children }: { children: unknown }) => children,
}));

const { button, click, flush, mount, router, setValue, stubFetch } = await import(
  './page-test-support'
);
const { default: Inbox } = await import('../pages/Inbox');

const ITEM: InboxItem = {
  run_id: 'r1',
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

function flat(node: Record<string, unknown>, prefix: string, out: Record<string, string> = {}) {
  for (const [name, value] of Object.entries(node)) {
    if (typeof value === 'string') out[`${prefix}.${name}`] = value;
    else flat(value as Record<string, unknown>, `${prefix}.${name}`, out);
  }
  return out;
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
