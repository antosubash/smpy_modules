// @vitest-environment happy-dom
import { updateI18n } from '@simple-module-py/i18n';
import { act } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import de from '../locales/de.json';
import { resetInboxTest } from './inbox-test-support';
import { flatten } from './utils/i18n';
import type { DeliveriesProps } from './utils/types';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());
vi.mock('@simple-module-py/ui/layouts/AdminLayout', () => ({
  AdminLayout: ({ children }: { children: unknown }) => children,
}));
vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }));

const { button, click, flush, mount, router, stubFetch } = await import('./page-test-support');
const { toast } = await import('sonner');
const { default: Deliveries } = await import('../pages/Deliveries');

function props(overrides: Partial<DeliveriesProps> = {}): DeliveriesProps {
  return {
    counts: { pending: 3, digest: 2, sent: 42, failed: 1, skipped: 4 },
    skipped_reasons: [
      { reason: 'email_off', count: 3 },
      { reason: 'no_email', count: 1 },
    ],
    recent_failures: [
      {
        id: 'fail-1',
        kind: 'demo.alpha',
        channel: 'email',
        error_code: 'send_timeout',
        attempts: 5,
        last_attempt_at: '2026-12-12T10:00:00Z',
      },
    ],
    can_retry: false,
    ...overrides,
  };
}

afterEach(resetInboxTest);

describe('Deliveries', () => {
  it('renders counts, skipped reasons, and recent failures read-only by default', async () => {
    const view = await mount(<Deliveries {...props()} />);
    expect(view.host.querySelector('[data-status-card="pending"]')?.textContent).toContain('3');
    expect(view.host.querySelector('[data-status-card="sent"]')?.textContent).toContain('42');
    expect(view.host.querySelector('[data-status-card="failed"]')?.textContent).toContain('1');
    expect(view.host.querySelector('[data-status-card="skipped"]')?.textContent).toContain('4');
    expect(view.host.querySelector('[data-skipped-reason="email_off"]')?.textContent).toContain(
      '3',
    );
    expect(view.host.querySelector('[data-skipped-reason="no_email"]')?.textContent).toContain('1');

    const row = view.host.querySelector('[data-failure-row="fail-1"]');
    expect(row?.textContent).toContain('demo.alpha');
    expect(row?.textContent).toContain('send_timeout');
    expect(row?.textContent).toContain('5');

    // Read-only by default: badge shown, no Retry button.
    expect(view.host.querySelector('[data-testid="read-only-badge"]')).not.toBeNull();
    expect(button('Retry', view.host)).toBeNull();
    view.unmount();
  });

  it('triggers retry POST, keeps button locked during reload, and unlocks onFinish', async () => {
    const calls = stubFetch({
      'POST /api/notifications/admin/deliveries/fail-1/retry': [
        200,
        { id: 'fail-1', status: 'pending' },
      ],
    });
    let finishReload: (() => void) | undefined;
    router.reload.mockImplementation((opts?: { onFinish?: () => void }) => {
      finishReload = opts?.onFinish;
    });

    const view = await mount(<Deliveries {...props({ can_retry: true })} />);
    expect(view.host.querySelector('[data-testid="read-only-badge"]')).toBeNull();
    const retryBtn = button('Retry', view.host);
    expect(retryBtn).not.toBeNull();
    await click(retryBtn);
    await flush();

    // Still locked until reload finishes; second click is ignored.
    const busyBtn = button('Retrying…', view.host);
    expect(busyBtn?.disabled).toBe(true);
    await click(busyBtn);
    await flush();
    expect(calls).toHaveLength(1);
    expect(calls[0]).toEqual({
      url: '/api/notifications/admin/deliveries/fail-1/retry',
      method: 'POST',
      body: null,
    });
    expect(toast.success).toHaveBeenCalledWith('Delivery queued for retry.');
    expect(router.reload).toHaveBeenCalledWith(
      expect.objectContaining({
        only: ['counts', 'skipped_reasons', 'recent_failures', 'can_retry'],
      }),
    );

    act(() => {
      finishReload?.();
    });
    await flush();
    expect(button('Retry', view.host)?.disabled).toBe(false);
    view.unmount();
  });

  it('shows localized inline alert on retry failure and clears it on refresh', async () => {
    stubFetch({
      'POST /api/notifications/admin/deliveries/fail-1/retry': [
        409,
        { detail: 'Only failed deliveries can be retried' },
      ],
    });
    const view = await mount(<Deliveries {...props({ can_retry: true })} />);
    await click(button('Retry', view.host));
    await flush();

    const alert = view.host.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain('Only failed deliveries can be retried.');
    expect(router.reload).not.toHaveBeenCalled();

    await click(button('Refresh', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')).toBeNull();
    expect(router.reload).toHaveBeenCalledTimes(1);
    view.unmount();
  });

  it('renders empty states when there are no skipped rows or failures', async () => {
    const view = await mount(
      <Deliveries
        {...props({
          counts: { pending: 0, digest: 0, sent: 10, failed: 0, skipped: 0 },
          skipped_reasons: [],
          recent_failures: [],
        })}
      />,
    );
    expect(view.host.textContent).toContain('No skipped deliveries.');
    expect(view.host.textContent).toContain('No failed deliveries.');
    view.unmount();
  });

  it('renders German locale including 409 and 404 retry errors', async () => {
    updateI18n({ locale: 'de', messages: flatten(de, 'notifications') });
    stubFetch({
      'POST /api/notifications/admin/deliveries/fail-1/retry': [
        409,
        { detail: 'Only failed deliveries can be retried' },
      ],
    });
    const view = await mount(<Deliveries {...props({ can_retry: true })} />);
    expect(view.host.textContent).toContain('Benachrichtigungs-Zustellungen');
    expect(view.host.textContent).toContain('Übersprungen nach Grund');
    expect(view.host.textContent).toContain('Aktuelle Fehler');

    await click(button('Erneut versuchen', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')?.textContent).toContain(
      'Nur fehlgeschlagene Zustellungen können erneut versucht werden.',
    );

    stubFetch({
      'POST /api/notifications/admin/deliveries/fail-1/retry': [404, { detail: 'Not found' }],
    });
    await click(button('Erneut versuchen', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')?.textContent).toContain(
      'Zustellung wurde nicht gefunden.',
    );
    view.unmount();
  });
});
