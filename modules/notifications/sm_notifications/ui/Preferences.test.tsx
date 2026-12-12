// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());
vi.mock('@simple-module-py/ui/layouts/AuthenticatedLayout', () => ({
  AuthenticatedLayout: ({ children }: { children: unknown }) => children,
}));
const toast = vi.hoisted(() => Object.assign(vi.fn(), { error: vi.fn(), success: vi.fn() }));
vi.mock('sonner', () => ({ toast }));

const { button, click, flush, mount, stubFetch } = await import('./page-test-support');
const { default: Preferences } = await import('../pages/Preferences');

const data = (extra: Record<string, unknown> = {}) => ({
  email_mode: 'immediate',
  email_available: true,
  push_available: false,
  vapid_public_key: '',
  kinds: [
    {
      key: 'demo.thing',
      label_key: 'demo.kinds.thing',
      module: 'demo',
      channels: { in_app: true, email: false, push: false },
    },
    {
      key: 'other.kind',
      label_key: '',
      module: 'other',
      channels: { in_app: true, email: true, push: true },
    },
  ],
  ...extra,
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  document.body.innerHTML = '';
});

describe('Preferences', () => {
  it('loads the settings and falls back to the key when a label is missing', async () => {
    stubFetch({ 'GET /api/notifications/preferences': [200, data()] });
    const view = await mount(<Preferences />);
    await flush();
    const text = view.host.textContent ?? '';
    expect(text).toContain('other.kind');
    expect(view.host.querySelectorAll('input[type="checkbox"]')).toHaveLength(6);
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
    await click(view.host.querySelector('input[data-kind="demo.thing"][data-channel="push"]'));
    await click(button('Save', view.host));
    await flush();
    const put = calls.find((c) => c.method === 'PUT');
    expect(put?.body).toEqual({
      email_mode: 'daily',
      kinds: [
        { key: 'demo.thing', channels: { in_app: true, email: true, push: true } },
        { key: 'other.kind', channels: { in_app: true, email: true, push: true } },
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
    const push = () =>
      view.host.querySelector<HTMLInputElement>(
        'input[data-kind="other.kind"][data-channel="push"]',
      );
    expect(email()?.disabled).toBe(false);
    expect(push()?.disabled).toBe(false);
    expect(view.host.textContent).not.toContain('Email and push need');
    await click(view.host.querySelector('input[data-kind="other.kind"][data-channel="in_app"]'));
    expect(email()?.disabled).toBe(true);
    expect(email()?.checked).toBe(false);
    expect(push()?.disabled).toBe(true);
    expect(push()?.checked).toBe(false);
    expect(view.host.textContent).toContain('Email and push need');
    await click(button('Save', view.host));
    await flush();
    const put = calls.find((c) => c.method === 'PUT');
    expect(put?.body).toMatchObject({
      kinds: [
        { key: 'demo.thing', channels: { in_app: true, email: false, push: false } },
        { key: 'other.kind', channels: { in_app: false, email: false, push: false } },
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

  it('shows push unavailable hint when web push is not configured', async () => {
    stubFetch({
      'GET /api/notifications/preferences': [200, data({ push_available: false })],
    });
    const view = await mount(<Preferences />);
    await flush();
    expect(view.host.textContent).toContain('Web push is not set up on this site');
    view.unmount();
  });

  it('shows push device unsupported hint when push is configured without PushManager', async () => {
    stubFetch({
      'GET /api/notifications/preferences': [
        200,
        data({ push_available: true, vapid_public_key: 'BTestKey' }),
      ],
    });
    const view = await mount(<Preferences />);
    await flush();
    expect(view.host.textContent).toContain('does not support push notifications');
    view.unmount();
  });

  it('reconciles browser subscription against server list and activates SW on enable', async () => {
    const fakeSub = {
      endpoint: 'https://push.example.com/sub/orphan',
      toJSON: () => ({
        endpoint: 'https://push.example.com/sub/orphan',
        keys: { p256dh: 'p256dh-val', auth: 'auth-val' },
      }),
      unsubscribe: vi.fn().mockResolvedValue(true),
    };
    const stateListeners: Array<() => void> = [];
    const installingWorker = {
      scriptURL: 'https://app.example.com/notifications/sw.js',
      state: 'installing',
      addEventListener: vi.fn((_ev: string, fn: () => void) => {
        stateListeners.push(fn);
      }),
      removeEventListener: vi.fn(),
    };
    const newReg = {
      active: null as unknown,
      waiting: null,
      installing: installingWorker,
      pushManager: {
        getSubscription: vi.fn().mockResolvedValue(null),
        subscribe: vi.fn().mockResolvedValue(fakeSub),
      },
    };
    const existingReg = {
      active: { scriptURL: 'https://app.example.com/notifications/sw.js', state: 'activated' },
      pushManager: {
        getSubscription: vi.fn().mockResolvedValue(fakeSub),
        subscribe: vi.fn().mockResolvedValue(fakeSub),
      },
    };
    const getRegistration = vi
      .fn()
      .mockResolvedValueOnce(existingReg)
      .mockResolvedValueOnce(undefined);
    const register = vi.fn().mockResolvedValue(newReg);
    const origSW = Object.getOwnPropertyDescriptor(navigator, 'serviceWorker');
    const origPM = Object.getOwnPropertyDescriptor(window, 'PushManager');
    const origNotif = Object.getOwnPropertyDescriptor(window, 'Notification');
    Object.defineProperty(navigator, 'serviceWorker', {
      configurable: true,
      value: { getRegistration, register },
    });
    Object.defineProperty(window, 'PushManager', { configurable: true, value: () => {} });
    Object.defineProperty(window, 'Notification', {
      configurable: true,
      value: { requestPermission: vi.fn().mockResolvedValue('granted') },
    });
    try {
      stubFetch({
        'GET /api/notifications/preferences': [
          200,
          data({ push_available: true, vapid_public_key: 'BTestKey' }),
        ],
        'GET /api/notifications/push/subscriptions': [
          200,
          { items: [{ id: 's1', endpoint: 'https://push.example.com/sub/other' }] },
        ],
        'POST /api/notifications/push/subscriptions': [
          201,
          { id: 's2', endpoint: fakeSub.endpoint },
        ],
      });
      const view = await mount(<Preferences />);
      await flush();
      expect(view.host.textContent).toContain('Not enabled on this device (1 subscribed)');
      expect(view.host.textContent).toContain('Enable on this device');
      const enableBtn = Array.from(view.host.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Enable on this device'),
      );
      expect(enableBtn).toBeTruthy();
      enableBtn?.click();
      await flush();
      expect(register).toHaveBeenCalledWith('/notifications/sw.js', { scope: '/notifications/' });
      expect(installingWorker.addEventListener).toHaveBeenCalledWith(
        'statechange',
        expect.any(Function),
      );
      expect(newReg.pushManager.subscribe).not.toHaveBeenCalled();
      installingWorker.state = 'activated';
      newReg.active = installingWorker;
      for (const listener of stateListeners) listener();
      await flush();
      expect(newReg.pushManager.subscribe).toHaveBeenCalledTimes(1);
      view.unmount();
    } finally {
      if (origSW) Object.defineProperty(navigator, 'serviceWorker', origSW);
      else delete (navigator as unknown as Record<string, unknown>).serviceWorker;
      if (origPM) Object.defineProperty(window, 'PushManager', origPM);
      else delete (window as unknown as Record<string, unknown>).PushManager;
      if (origNotif) Object.defineProperty(window, 'Notification', origNotif);
      else delete (window as unknown as Record<string, unknown>).Notification;
    }
  });
});
