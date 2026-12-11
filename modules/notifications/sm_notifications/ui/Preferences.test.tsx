// @vitest-environment happy-dom
import { updateI18n } from '@simple-module-py/i18n';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());
vi.mock('@simple-module-py/ui/layouts/AuthenticatedLayout', () => ({
  AuthenticatedLayout: ({ children }: { children: unknown }) => children,
}));
const toast = vi.hoisted(() => Object.assign(vi.fn(), { error: vi.fn(), success: vi.fn() }));
vi.mock('sonner', () => ({ toast }));

const { button, click, flush, mount, router, stubFetch } = await import('./page-test-support');
const { default: Preferences } = await import('../pages/Preferences');

const data = (extra: Record<string, unknown> = {}) => ({
  email_mode: 'immediate',
  email_available: true,
  kinds: [
    {
      key: 'demo.thing',
      label_key: 'demo.kinds.thing',
      module: 'demo',
      channels: { in_app: true, email: false },
    },
    { key: 'other.kind', label_key: '', module: 'other', channels: { in_app: true, email: true } },
  ],
  ...extra,
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  updateI18n({ locale: 'en', messages: {} });
  document.body.innerHTML = '';
});

describe('Preferences', () => {
  it('loads the settings and falls back to the key when a label is missing', async () => {
    stubFetch({ 'GET /api/notifications/preferences': [200, data()] });
    const view = await mount(<Preferences />);
    await flush();
    const text = view.host.textContent ?? '';
    expect(text).toContain('other.kind');
    expect(view.host.querySelectorAll('input[type="checkbox"]')).toHaveLength(4);
    view.unmount();
  });

  it('saves the chosen mode and channels, then toasts', async () => {
    const calls = stubFetch({
      'GET /api/notifications/preferences': [200, data()],
      'PUT /api/notifications/preferences': [200, data({ email_mode: 'daily' })],
    });
    const view = await mount(<Preferences />);
    await flush();
    await click(view.host.querySelector('input[type="radio"][value="daily"]'));
    await click(view.host.querySelector('input[data-kind="demo.thing"][data-channel="email"]'));
    await click(button('Save', view.host));
    await flush();
    const put = calls.find((c) => c.method === 'PUT');
    expect(put?.body).toEqual({
      email_mode: 'daily',
      kinds: [
        { key: 'demo.thing', channels: { in_app: true, email: true } },
        { key: 'other.kind', channels: { in_app: true, email: true } },
      ],
    });
    expect(toast.success).toHaveBeenCalledWith('Settings saved.');
    view.unmount();
  });

  it('shows the server message on a 422', async () => {
    stubFetch({
      'GET /api/notifications/preferences': [200, data()],
      'PUT /api/notifications/preferences': [422, { detail: 'unknown notification kind: x' }],
    });
    const view = await mount(<Preferences />);
    await flush();
    await click(button('Save', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')?.textContent).toContain(
      'unknown notification kind: x',
    );
    expect(toast.success).not.toHaveBeenCalled();
    view.unmount();
  });

  it('disables the email mode with a hint when email is not available', async () => {
    stubFetch({ 'GET /api/notifications/preferences': [200, data({ email_available: false })] });
    const view = await mount(<Preferences />);
    await flush();
    for (const radio of view.host.querySelectorAll('input[type="radio"]')) {
      expect((radio as HTMLInputElement).disabled).toBe(true);
    }
    expect(view.host.textContent).toContain('Email is not set up');
    view.unmount();
  });

  it('disables email for a kind whose in-app channel is off, with a hint', async () => {
    const calls = stubFetch({
      'GET /api/notifications/preferences': [200, data()],
      'PUT /api/notifications/preferences': [200, data()],
    });
    const view = await mount(<Preferences />);
    await flush();
    const email = () =>
      view.host.querySelector<HTMLInputElement>(
        'input[data-kind="other.kind"][data-channel="email"]',
      );
    expect(email()?.disabled).toBe(false);
    expect(view.host.textContent).not.toContain('Email needs');
    await click(view.host.querySelector('input[data-kind="other.kind"][data-channel="in_app"]'));
    expect(email()?.disabled).toBe(true);
    expect(email()?.checked).toBe(false);
    expect(view.host.textContent).toContain('Email needs');
    await click(button('Save', view.host));
    await flush();
    const put = calls.find((c) => c.method === 'PUT');
    expect(put?.body).toMatchObject({
      kinds: [
        { key: 'demo.thing', channels: { in_app: true, email: false } },
        { key: 'other.kind', channels: { in_app: false, email: false } },
      ],
    });
    view.unmount();
  });

  it('disables Save and sends one request while saving', async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const calls = stubFetch({ 'GET /api/notifications/preferences': [200, data()] });
    const fallback = vi.mocked(fetch).getMockImplementation();
    vi.mocked(fetch).mockImplementation(async (input) => {
      if ((input as Request).method !== 'PUT') return fallback?.(input) as Promise<Response>;
      calls.push({ url: 'PUT', method: 'PUT', body: null });
      await gate;
      return Response.json(data());
    });
    const view = await mount(<Preferences />);
    await flush();
    await click(button('Save', view.host));
    await click(button('Save', view.host));
    await click(button('Save', view.host));
    expect(button('Save', view.host)?.disabled).toBe(true);
    expect(button('Save', view.host)?.getAttribute('aria-busy')).toBe('true');
    release();
    await flush();
    expect(calls.filter((c) => c.method === 'PUT')).toHaveLength(1);
    expect(toast.success).toHaveBeenCalledTimes(1);
    view.unmount();
  });

  it('restores the previous email setting when In the app is turned off and back on', async () => {
    stubFetch({ 'GET /api/notifications/preferences': [200, data()] });
    const view = await mount(<Preferences />);
    await flush();
    const inApp = () =>
      view.host.querySelector<HTMLInputElement>(
        'input[data-kind="other.kind"][data-channel="in_app"]',
      );
    const email = () =>
      view.host.querySelector<HTMLInputElement>(
        'input[data-kind="other.kind"][data-channel="email"]',
      );
    expect(email()?.checked).toBe(true);
    await click(inApp());
    expect(email()?.checked).toBe(false);
    expect(email()?.disabled).toBe(true);
    await click(inApp());
    expect(email()?.disabled).toBe(false);
    expect(email()?.checked).toBe(true);
    view.unmount();
  });

  it('guards navigation and browser Back when dirty and clears the guard after saving', async () => {
    const savedData = data({ email_mode: 'daily' });
    stubFetch({
      'GET /api/notifications/preferences': [200, data()],
      'PUT /api/notifications/preferences': [200, savedData],
    });
    const navListeners = new Set<(event: Event) => void>();
    vi.stubGlobal('navigation', {
      addEventListener: (_type: string, fn: (event: Event) => void) => navListeners.add(fn),
      removeEventListener: (_type: string, fn: (event: Event) => void) => navListeners.delete(fn),
    });
    const stopListening = vi.fn();
    vi.mocked(router.on).mockReturnValue(stopListening);
    const confirm = vi.fn(() => false);
    vi.stubGlobal('confirm', confirm);
    const view = await mount(<Preferences />);
    await flush();

    // Clean: no Inertia `before` listener is active and browser Back is allowed without prompting.
    expect(vi.mocked(router.on)).not.toHaveBeenCalled();
    const cleanBack = Object.assign(new Event('navigate', { cancelable: true }), {
      navigationType: 'traverse',
      canIntercept: true,
      destination: { url: 'http://localhost/notifications' },
    });
    for (const fn of navListeners) fn(cleanBack);
    expect(confirm).not.toHaveBeenCalled();
    expect(cleanBack.defaultPrevented).toBe(false);

    // Make dirty: Inertia visit is blocked when user cancels confirm, partial reload is allowed.
    await click(view.host.querySelector('input[type="radio"][value="daily"]'));
    const beforeCall = vi
      .mocked(router.on)
      .mock.calls.find(([eventName]) => eventName === 'before');
    const onBefore = beforeCall?.[1] as
      | ((event: {
          detail: { visit: { only: string[]; prefetch?: boolean; url: URL } };
        }) => boolean)
      | undefined;
    expect(onBefore).toBeDefined();

    const url = new URL('http://localhost/notifications');
    expect(onBefore?.({ detail: { visit: { only: ['unread'], url } } })).toBe(true);
    expect(confirm).not.toHaveBeenCalled();

    expect(onBefore?.({ detail: { visit: { only: [], url } } })).toBe(false);
    expect(confirm).toHaveBeenCalledTimes(1);

    // Browser Back/Forward traversal is guarded via the Navigation API.
    const dirtyBack = Object.assign(new Event('navigate', { cancelable: true }), {
      navigationType: 'traverse',
      canIntercept: true,
      destination: { url: 'http://localhost/notifications' },
    });
    for (const fn of navListeners) fn(dirtyBack);
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(dirtyBack.defaultPrevented).toBe(true);

    const unload = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(unload);
    expect(unload.defaultPrevented).toBe(true);

    // Save clears dirty state and detaches the Inertia guard.
    await click(button('Save', view.host));
    await flush();
    expect(stopListening).toHaveBeenCalledTimes(1);
    confirm.mockClear();

    const afterBack = Object.assign(new Event('navigate', { cancelable: true }), {
      navigationType: 'traverse',
      canIntercept: true,
      destination: { url: 'http://localhost/notifications' },
    });
    for (const fn of navListeners) fn(afterBack);
    expect(confirm).not.toHaveBeenCalled();
    expect(afterBack.defaultPrevented).toBe(false);

    const afterUnload = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(afterUnload);
    expect(afterUnload.defaultPrevented).toBe(false);
    view.unmount();
  });

  it('localises kind labels and falls back to label or key instead of leaking raw dotted keys', async () => {
    const prefs = data({
      kinds: [
        {
          key: 'demo.approval_requested',
          label_key: 'host.notifications.demo_approval_requested',
          label: 'Demo approval requests',
          module: 'demo',
          channels: { in_app: true, email: true },
        },
        {
          key: 'untranslated.kind',
          label_key: 'missing.namespace.label',
          label: 'Readable fallback',
          module: 'untranslated',
          channels: { in_app: true, email: false },
        },
        {
          key: 'bare.kind',
          label_key: 'missing.bare.label',
          label: '',
          module: 'bare',
          channels: { in_app: true, email: false },
        },
      ],
    });
    updateI18n({
      locale: 'de',
      messages: { 'host.notifications.demo_approval_requested': 'Demo-Freigabeanfragen' },
    });
    stubFetch({ 'GET /api/notifications/preferences': [200, prefs] });
    const view = await mount(<Preferences />);
    await flush();
    const text = view.host.textContent ?? '';
    expect(text).toContain('Demo-Freigabeanfragen');
    expect(text).toContain('Readable fallback');
    expect(text).toContain('bare.kind');
    expect(text).not.toContain('missing.namespace.label');
    expect(text).not.toContain('missing.bare.label');
    view.unmount();
  });
});
