// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { RunsProps } from './utils/types';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());
vi.mock('@simple-module-py/ui/layouts/AdminLayout', () => ({
  AdminLayout: ({ children }: { children: unknown }) => children,
}));

const { button, click, flush, mount, router, setValue, stubFetch } = await import(
  './page-test-support'
);
const { default: Runs } = await import('../pages/Runs');

const RUN = {
  id: 'r1',
  name: 'demo.approval',
  version: 1,
  status: 'waiting' as const,
  stuck: true,
  attempts: 1,
  start_key: null,
  initiator_user_id: 'u-42',
  initiator_name: null,
  created_at: '2026-12-04T10:00:00+00:00',
  updated_at: '2026-12-04T10:05:00+00:00',
  finished_at: null,
  wake_at: null,
};

function props(overrides: Partial<RunsProps> = {}): RunsProps {
  return {
    runs: [RUN],
    counts: {
      pending: 0,
      running: 2,
      sleeping: 1,
      waiting: 3,
      completed: 7,
      failed: 4,
      cancelled: 0,
      stuck: 5,
    },
    filters: { status: null, name: null },
    definitions: ['demo.approval', 'billing.sync'],
    page: 1,
    pages: 2,
    total: 30,
    can: { manage: true, startDemo: false },
    ...overrides,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  document.body.innerHTML = '';
});

describe('Runs', () => {
  it('renders the status counts and a row linking to the run', async () => {
    const view = await mount(<Runs {...props()} />);
    const counts = view.host.querySelector('[data-testid="run-counts"]');
    expect(counts?.textContent).toContain('Waiting');
    expect(counts?.textContent).toContain('3');
    expect(counts?.textContent).toContain('Stuck');
    expect(counts?.textContent).toContain('5');
    const link = view.host.querySelector('a[href="/admin/workflows/r1"]');
    expect(link?.textContent).toContain('demo.approval');
    const row = link?.closest('tr');
    expect(row?.textContent).toContain('Waiting');
    expect(row?.textContent).toContain('Stuck');
    expect(row?.textContent).toContain('u-42');
    view.unmount();
  });

  it('links to the definitions page from the header', async () => {
    const view = await mount(<Runs {...props()} />);
    const link = view.host.querySelector('a[href="/admin/workflows/definitions"]');
    expect(link?.textContent).toBe('Definitions');
    view.unmount();
  });

  it('shows the empty state without runs', async () => {
    const view = await mount(<Runs {...props({ runs: [], total: 0, pages: 1 })} />);
    expect(view.host.textContent).toContain('No runs match these filters.');
    view.unmount();
  });

  it('navigates when the status filter changes, keeping the name', async () => {
    const view = await mount(
      <Runs {...props({ filters: { status: null, name: 'demo.approval' } })} />,
    );
    const select = view.host.querySelector<HTMLSelectElement>('#workflows-filter-status');
    if (!select) throw new Error('no status filter');
    await setValue(select, 'failed');
    expect(router.get).toHaveBeenCalledWith(
      '/admin/workflows/',
      { status: 'failed', name: 'demo.approval' },
      { preserveScroll: true },
    );
    view.unmount();
  });

  it('navigates when the definition filter changes', async () => {
    const view = await mount(<Runs {...props()} />);
    const select = view.host.querySelector<HTMLSelectElement>('#workflows-filter-name');
    if (!select) throw new Error('no name filter');
    await setValue(select, 'billing.sync');
    expect(router.get).toHaveBeenCalledWith(
      '/admin/workflows/',
      { name: 'billing.sync' },
      { preserveScroll: true },
    );
    view.unmount();
  });

  it('filters by a count card, including stuck', async () => {
    const view = await mount(<Runs {...props()} />);
    await click(view.host.querySelector('[data-status="stuck"]'));
    expect(router.get).toHaveBeenCalledWith(
      '/admin/workflows/',
      { status: 'stuck' },
      { preserveScroll: true },
    );
    view.unmount();
  });

  it('pages forward keeping the filters', async () => {
    const view = await mount(<Runs {...props({ filters: { status: 'failed', name: null } })} />);
    await click(button('Next', view.host));
    expect(router.get).toHaveBeenCalledWith(
      '/admin/workflows/',
      { status: 'failed', page: '2' },
      { preserveScroll: true },
    );
    expect(button('Previous', view.host)?.disabled).toBe(true);
    view.unmount();
  });

  it('hides the demo button unless allowed', async () => {
    const view = await mount(<Runs {...props()} />);
    expect(button('Start demo run', view.host)).toBeNull();
    view.unmount();
  });

  it('starts the demo run and shows its approval link in a dialog', async () => {
    const calls = stubFetch({
      'POST /api/workflows/demo/start': [
        200,
        { run_id: 'new-1', created: true, approval_path: '/admin/workflows/approve?t=abc' },
      ],
    });
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    const view = await mount(<Runs {...props({ can: { manage: true, startDemo: true } })} />);
    await click(button('Start demo run', view.host));
    await flush();
    expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual(['POST /api/workflows/demo/start']);
    expect(router.visit).not.toHaveBeenCalled();
    expect(router.reload).toHaveBeenCalled();
    const dialog = document.querySelector('[role="dialog"]');
    expect(dialog?.textContent).toContain('Demo run started');
    const link = `${window.location.origin}/admin/workflows/approve?t=abc`;
    expect(dialog?.querySelector('input')?.value).toBe(link);
    expect(dialog?.querySelector('a[href="/admin/workflows/approve?t=abc"]')).not.toBeNull();
    expect(dialog?.querySelector('a[href="/admin/workflows/new-1"]')).not.toBeNull();
    await click(button('Copy link', document.body));
    expect(writeText).toHaveBeenCalledWith(link);
    expect(button('Copied', document.body)).not.toBeNull();
    await click(button('Close', document.body));
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    view.unmount();
  });

  it('selects the link when the clipboard is unavailable', async () => {
    stubFetch({
      'POST /api/workflows/demo/start': [
        200,
        { run_id: 'new-1', created: true, approval_path: '/admin/workflows/approve?t=abc' },
      ],
    });
    vi.stubGlobal('navigator', {
      clipboard: {
        writeText: vi.fn(async () => {
          throw new Error('denied');
        }),
      },
    });
    const view = await mount(<Runs {...props({ can: { manage: true, startDemo: true } })} />);
    await click(button('Start demo run', view.host));
    await flush();
    const input = document.querySelector('[role="dialog"] input') as HTMLInputElement;
    const select = vi.spyOn(input, 'select');
    await click(button('Copy link', document.body));
    expect(select).toHaveBeenCalled();
    expect(button('Copied', document.body)).toBeNull();
    view.unmount();
  });

  it('says so when the demo cannot start', async () => {
    stubFetch({ 'POST /api/workflows/demo/start': [409, { detail: 'nope' }] });
    const view = await mount(<Runs {...props({ can: { manage: true, startDemo: true } })} />);
    await click(button('Start demo run', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')?.textContent).toBe(
      'The demo run could not be started.',
    );
    expect(router.visit).not.toHaveBeenCalled();
    view.unmount();
  });
});
