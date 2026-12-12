// @vitest-environment happy-dom
import { updateI18n } from '@simple-module-py/i18n';
import { act } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());
vi.mock('@simple-module-py/ui/layouts/AuthenticatedLayout', () => ({
  AuthenticatedLayout: ({ children }: { children: unknown }) => children,
}));
const toast = vi.hoisted(() => Object.assign(vi.fn(), { error: vi.fn(), success: vi.fn() }));
vi.mock('sonner', () => ({ toast }));

const { button, click, flush, mount, router, stubFetch } = await import('./page-test-support');
const { default: Preferences } = await import('../pages/Preferences');

const prefsData = (extra: Record<string, unknown> = {}) => ({
  email_mode: 'immediate',
  email_available: true,
  push_available: false,
  vapid_public_key: '',
  kinds: [
    {
      key: 'demo.alpha',
      label_key: 'demo.alpha',
      module: 'demo',
      channels: { in_app: true, email: false, push: false },
    },
    {
      key: 'other.kind',
      label_key: 'other.kind',
      module: 'other',
      channels: { in_app: true, email: true, push: true },
    },
  ],
  ...extra,
});

function stubNavigation() {
  const listeners = new Set<(event: Event) => void>();
  vi.stubGlobal('navigation', {
    addEventListener: (_type: string, fn: (event: Event) => void) => listeners.add(fn),
    removeEventListener: (_type: string, fn: (event: Event) => void) => listeners.delete(fn),
  });
  return () => {
    const event = Object.assign(new Event('navigate', { cancelable: true }), {
      navigationType: 'traverse',
      canIntercept: true,
      destination: { url: 'http://localhost/notifications' },
    });
    for (const fn of listeners) fn(event);
    return event;
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  updateI18n({ locale: 'en', messages: {} });
  document.body.innerHTML = '';
});

describe('Preferences UX and i18n', () => {
  it('restores the previous email setting when In the app is turned off and back on', async () => {
    stubFetch({ 'GET /api/notifications/preferences': [200, prefsData()] });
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
    const push = () =>
      view.host.querySelector<HTMLInputElement>(
        'input[data-kind="other.kind"][data-channel="push"]',
      );
    expect(email()?.checked).toBe(true);
    expect(push()?.checked).toBe(true);
    await click(inApp());
    expect(email()?.checked).toBe(false);
    expect(email()?.disabled).toBe(true);
    expect(push()?.checked).toBe(false);
    expect(push()?.disabled).toBe(true);
    await click(inApp());
    expect(email()?.disabled).toBe(false);
    expect(email()?.checked).toBe(true);
    expect(push()?.disabled).toBe(false);
    expect(push()?.checked).toBe(true);
    view.unmount();
  });

  it('guards navigation and browser Back when dirty and while save is pending, clearing after save', async () => {
    const savedData = prefsData({ email_mode: 'daily' });
    let releasePut = () => {};
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: Request) => {
        if (input.method === 'GET') return Response.json(prefsData());
        await new Promise<void>((resolve) => {
          releasePut = resolve;
        });
        return Response.json(savedData);
      }),
    );
    const fireBack = stubNavigation();
    const stopListening = vi.fn();
    vi.mocked(router.on).mockReturnValue(stopListening);
    const confirm = vi.fn(() => false);
    vi.stubGlobal('confirm', confirm);
    const view = await mount(<Preferences />);
    await flush();

    // Clean: no Inertia `before` listener and Back is allowed without prompting.
    expect(vi.mocked(router.on)).not.toHaveBeenCalled();
    expect(fireBack().defaultPrevented).toBe(false);
    expect(confirm).not.toHaveBeenCalled();

    // Dirty: Inertia visit and Back are guarded, same-path state-preserving reload is allowed.
    await click(view.host.querySelector('input[type="radio"][value="daily"]'));
    const onBefore = vi
      .mocked(router.on)
      .mock.calls.find(([eventName]) => eventName === 'before')?.[1] as
      | ((event: {
          detail: {
            visit: { method: string; only: string[]; preserveState: boolean; url: URL };
          };
        }) => boolean)
      | undefined;
    expect(onBefore).toBeDefined();

    const samePath = new URL(window.location.href);
    const inboxUrl = new URL('/notifications', window.location.origin);
    expect(
      onBefore?.({
        detail: { visit: { method: 'get', only: ['unread'], preserveState: true, url: samePath } },
      }),
    ).toBe(true);
    expect(confirm).not.toHaveBeenCalled();

    // A partial visit to a different page (Inbox) still prompts.
    expect(
      onBefore?.({
        detail: { visit: { method: 'get', only: ['unread'], preserveState: true, url: inboxUrl } },
      }),
    ).toBe(false);
    expect(confirm).toHaveBeenCalledTimes(1);

    expect(
      onBefore?.({
        detail: { visit: { method: 'get', only: [], preserveState: false, url: inboxUrl } },
      }),
    ).toBe(false);
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(fireBack().defaultPrevented).toBe(true);
    expect(confirm).toHaveBeenCalledTimes(3);

    // An i18n catalogue update (e.g. from a live partial reload) must not refetch or wipe the draft.
    await act(async () => {
      updateI18n({ locale: 'en', messages: { 'host.notifications.demo': 'Demo' } });
    });
    await flush();
    expect(
      view.host.querySelector<HTMLInputElement>('input[type="radio"][value="daily"]')?.checked,
    ).toBe(true);
    expect(fireBack().defaultPrevented).toBe(true);
    expect(confirm).toHaveBeenCalledTimes(4);

    // While the JSON PUT is still pending, navigation and Back remain guarded.
    await click(button('Save', view.host));
    expect(
      onBefore?.({
        detail: { visit: { method: 'get', only: [], preserveState: false, url: inboxUrl } },
      }),
    ).toBe(false);
    expect(fireBack().defaultPrevented).toBe(true);
    expect(confirm).toHaveBeenCalledTimes(6);

    // Once the PUT resolves, dirty state clears and the guard detaches.
    releasePut();
    await flush();
    expect(stopListening).toHaveBeenCalledTimes(1);
    confirm.mockClear();
    expect(fireBack().defaultPrevented).toBe(false);
    expect(confirm).not.toHaveBeenCalled();

    const afterUnload = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(afterUnload);
    expect(afterUnload.defaultPrevented).toBe(false);
    view.unmount();
  });

  it('localises kind labels, preserves a defined translation equal to its key, and falls back cleanly', async () => {
    const prefs = prefsData({
      kinds: [
        {
          key: 'demo.approval_requested',
          label_key: 'host.notifications.demo_approval_requested',
          label: 'Demo approval requests',
          module: 'demo',
          channels: { in_app: true, email: true },
        },
        {
          key: 'exact.kind',
          label_key: 'exact.label',
          label: 'Should not override defined translation',
          module: 'exact',
          channels: { in_app: true, email: false },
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
      messages: {
        'host.notifications.demo_approval_requested': 'Demo-Freigabeanfragen',
        'exact.label': 'exact.label',
      },
    });
    stubFetch({ 'GET /api/notifications/preferences': [200, prefs] });
    const view = await mount(<Preferences />);
    await flush();
    const text = view.host.textContent ?? '';
    expect(text).toContain('Demo-Freigabeanfragen');
    expect(text).toContain('exact.label');
    expect(text).not.toContain('Should not override defined translation');
    expect(text).toContain('Readable fallback');
    expect(text).toContain('bare.kind');
    expect(text).not.toContain('missing.namespace.label');
    expect(text).not.toContain('missing.bare.label');
    view.unmount();
  });
});
