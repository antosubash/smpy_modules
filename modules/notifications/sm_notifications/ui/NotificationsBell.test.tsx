// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());
vi.mock('@simple-module-py/realtime', () => ({ useRealtime: vi.fn() }));

const { mount, page } = await import('./page-test-support');
const { useRealtime } = await import('@simple-module-py/realtime');
const { NotificationsBell } = await import('./components/NotificationsBell');

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  document.body.innerHTML = '';
});

describe('NotificationsBell', () => {
  it('links to the inbox and shows the count', async () => {
    page.props = { notifications: { unread: 3 }, auth: { user: { id: 'u-1' } } };
    const view = await mount(<NotificationsBell />);
    const link = view.host.querySelector('a');
    expect(link?.getAttribute('href')).toBe('/notifications');
    expect(link?.getAttribute('aria-label')).toBe('Notifications, 3 unread');
    expect(link?.textContent).toBe('3');
    view.unmount();
  });

  it('shows 99+ at the cap', async () => {
    page.props = { notifications: { unread: 99 }, auth: { user: { id: 'u-1' } } };
    const view = await mount(<NotificationsBell />);
    expect(view.host.textContent).toBe('99+');
    view.unmount();
  });

  it('has no badge at zero or for an anonymous visitor', async () => {
    page.props = { notifications: { unread: 0 }, auth: { user: { id: 'u-1' } } };
    const view = await mount(<NotificationsBell />);
    expect(view.host.textContent).toBe('');
    view.unmount();
    page.props = {};
    const anon = await mount(<NotificationsBell />);
    expect(anon.host.querySelector('a')).toBeNull();
    anon.unmount();
  });

  it('reads the count from the inbox page prop where the page overrides the shared one', async () => {
    page.props = {
      notifications: { items: [], next_cursor: null },
      unread: 7,
      auth: { user: { id: 'u-1' } },
    };
    const view = await mount(<NotificationsBell />);
    expect(view.host.textContent).toBe('7');
    view.unmount();
  });

  it('listens on the user channel for the notifications prop', async () => {
    page.props = { notifications: { unread: 1 }, auth: { user: { id: 'u-1' } } };
    const view = await mount(<NotificationsBell />);
    expect(useRealtime).toHaveBeenCalledWith(
      expect.objectContaining({ channel: 'notifications', key: 'u-1', only: ['notifications'] }),
    );
    view.unmount();
  });
});
