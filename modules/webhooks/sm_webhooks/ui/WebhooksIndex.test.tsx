// @vitest-environment happy-dom
import { updateI18n } from '@simple-module-py/i18n';
import { act } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import de from '../locales/de.json';
import en from '../locales/en.json';
import { flatten } from './utils/i18n';
import type { WebhooksPageProps } from './utils/types';

vi.mock('@inertiajs/react', async () =>
  (await import('./page-tests/page-test-support')).inertiaMock(),
);
vi.mock('@simple-module-py/ui/layouts/AdminLayout', () => ({
  AdminLayout: ({ children }: { children: unknown }) => children,
}));
vi.mock('sonner', () => ({
  toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

const { button, click, flush, mount, router, stubFetch } = await import(
  './page-tests/page-test-support'
);
const { toast } = await import('sonner');
const { default: WebhooksIndex } = await import('../pages/Index');

function baseProps(overrides: Partial<WebhooksPageProps> = {}): WebhooksPageProps {
  return {
    endpoints: [
      {
        id: 'ep-1',
        name: 'Orders Hook',
        url: 'https://hooks.example.com/orders',
        events: ['webhooks.test'],
        enabled: true,
        consecutive_failures: 0,
        disabled_reason: null,
        has_previous_secret: false,
        previous_secret_expires_at: null,
        created_at: '2026-12-12T10:00:00Z',
        updated_at: '2026-12-12T10:00:00Z',
      },
    ],
    deliveries: [
      {
        id: 'del-1',
        endpoint_id: 'ep-1',
        endpoint_name: 'Orders Hook',
        event_name: 'webhooks.test',
        event_id: 'evt-1',
        status: 'dead',
        attempts: 5,
        next_attempt_at: '2026-12-12T10:05:00Z',
        http_status: 500,
        error_code: 'http_error',
        response_snippet: 'boom',
        delivered_at: null,
        created_at: '2026-12-12T10:00:00Z',
      },
    ],
    deliveries_total: 1,
    events: [
      {
        name: 'webhooks.test',
        label_key: 'webhooks.events.test_label',
        description_key: 'webhooks.events.test_desc',
      },
    ],
    can_manage: false,
    ...overrides,
  };
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  router.reload.mockReset();
  (toast.success as ReturnType<typeof vi.fn>).mockReset();
  updateI18n({ locale: 'en', messages: flatten(en, 'webhooks') });
});

describe('WebhooksIndex', () => {
  it('renders read-only by default when can_manage is false', async () => {
    const view = await mount(<WebhooksIndex {...baseProps()} />);
    expect(view.host.querySelector('[data-testid="read-only-badge"]')).not.toBeNull();
    expect(button('New endpoint', view.host)).toBeNull();
    expect(button('Rotate secret', view.host)).toBeNull();
    expect(view.host.textContent).toContain('Orders Hook');
    view.unmount();
  });

  it('creates an endpoint and displays signing secret once', async () => {
    const calls = stubFetch({
      'POST /api/webhooks/endpoints': [
        201,
        {
          ...baseProps().endpoints[0],
          id: 'ep-2',
          name: 'Billing Hook',
          url: 'https://hooks.example.com/billing',
          signing_secret: 'whsec_copy_me_once',
        },
      ],
    });
    const events = [
      { name: 'events.published', label_key: 'events.webhooks.published', description_key: null },
      ...baseProps().events,
    ];
    const view = await mount(<WebhooksIndex {...baseProps({ can_manage: true, events })} />);
    await click(button('New endpoint', view.host));

    // No event is subscribed until the admin ticks it.
    const boxes = Array.from(
      document.body.querySelectorAll<HTMLLabelElement>(
        '[data-testid="endpoint-form-dialog"] label',
      ),
    ).filter((label) => label.querySelector('.font-mono'));
    expect(boxes.map((label) => label.querySelector('input')?.checked)).toEqual([false, false]);
    await click(boxes[1].querySelector('input'));

    const nameInput = document.body.querySelector('#webhook-name') as HTMLInputElement;
    const urlInput = document.body.querySelector('#webhook-url') as HTMLInputElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
      setter?.call(nameInput, 'Billing Hook');
      nameInput.dispatchEvent(new Event('input', { bubbles: true }));
      setter?.call(urlInput, 'https://hooks.example.com/billing');
      urlInput.dispatchEvent(new Event('input', { bubbles: true }));
    });
    await click(button('Save', document.body));
    await flush();

    expect(calls).toHaveLength(1);
    expect(calls[0].body).toMatchObject({ events: ['webhooks.test'] });
    expect(view.host.querySelector('[data-testid="signing-secret-value"]')?.textContent).toBe(
      'whsec_copy_me_once',
    );
    expect(toast.success).toHaveBeenCalledWith('Webhook endpoint created.');
    view.unmount();
  });

  it('confirms rotation, sends test event, and respects cancel on delete', async () => {
    const calls = stubFetch({
      'POST /api/webhooks/endpoints/ep-1/rotate-secret': [
        200,
        {
          id: 'ep-1',
          signing_secret: 'whsec_rotated_secret',
          previous_secret_expires_at: '2026-12-13T10:00:00Z',
        },
      ],
      'POST /api/webhooks/endpoints/ep-1/test': [
        200,
        { delivery_id: 'del-2', event_id: 'evt-2', event_name: 'webhooks.test' },
      ],
      'GET /api/webhooks/deliveries?limit=50': [200, { items: baseProps().deliveries, total: 1 }],
    });
    const view = await mount(<WebhooksIndex {...baseProps({ can_manage: true })} />);

    // Cancel delete produces no API call.
    await click(button('Delete', view.host));
    const confirmDialog = document.body.querySelector('[data-testid="endpoint-confirm-dialog"]');
    expect(confirmDialog?.textContent).toContain('Orders Hook');
    await click(button('Cancel', document.body));
    await flush();
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false);

    // Confirm rotate triggers rotation and reveals secret banner.
    await click(button('Rotate secret', view.host));
    const rotateDialog = document.body.querySelector(
      '[data-testid="endpoint-confirm-dialog"]',
    ) as HTMLElement;
    expect(rotateDialog.textContent).toContain('Orders Hook');
    await click(button('Rotate secret', rotateDialog));
    await flush();
    expect(view.host.querySelector('[data-testid="signing-secret-value"]')?.textContent).toBe(
      'whsec_rotated_secret',
    );

    await click(button('Send test', view.host));
    await flush();
    expect(calls.some((c) => c.url === '/api/webhooks/endpoints/ep-1/test')).toBe(true);
    view.unmount();
  });

  it('switches to delivery log, filters, paginates, and redelivers', async () => {
    const calls = stubFetch({
      'GET /api/webhooks/deliveries?status=dead&limit=50': [
        200,
        { items: baseProps().deliveries, total: 55 },
      ],
      'GET /api/webhooks/deliveries?status=dead&limit=50&offset=50': [
        200,
        { items: baseProps().deliveries, total: 55 },
      ],
      'POST /api/webhooks/deliveries/del-1/redeliver': [
        200,
        { ...baseProps().deliveries[0], status: 'pending', attempts: 0 },
      ],
    });
    const view = await mount(<WebhooksIndex {...baseProps({ can_manage: true })} />);
    await click(button('Delivery log', view.host));

    const statusSelect = view.host.querySelector(
      'select[aria-label="Status"]',
    ) as HTMLSelectElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')?.set;
      setter?.call(statusSelect, 'dead');
      statusSelect.dispatchEvent(new Event('change', { bubbles: true }));
    });
    await flush();
    expect(calls.some((c) => c.url === '/api/webhooks/deliveries?status=dead&limit=50')).toBe(true);

    // Pagination Next button requests offset=50.
    await click(button('Next', view.host));
    await flush();
    expect(
      calls.some((c) => c.url === '/api/webhooks/deliveries?status=dead&limit=50&offset=50'),
    ).toBe(true);

    await click(button('Redeliver', view.host));
    await flush();
    expect(calls.some((c) => c.url === '/api/webhooks/deliveries/del-1/redeliver')).toBe(true);
    expect(toast.success).toHaveBeenCalledWith('Delivery queued for redelivery.');
    view.unmount();
  });

  it('handles clipboard unavailable without falsely reporting copied', async () => {
    const { SecretOnceBanner } = await import('./components/SecretOnceBanner');
    Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });
    const view = await mount(<SecretOnceBanner secret="whsec_one" onDismiss={vi.fn()} />);
    await click(button('Copy secret', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')?.textContent).toContain(
      'Could not copy to clipboard',
    );
    expect(button('Copied', view.host)).toBeNull();
    view.unmount();
  });

  it('renders German translations cleanly', async () => {
    updateI18n({ locale: 'de', messages: flatten(de, 'webhooks') });
    const view = await mount(<WebhooksIndex {...baseProps({ can_manage: false })} />);
    expect(view.host.querySelector('[data-testid="read-only-badge"]')?.textContent).toBe(
      'Schreibgeschützt',
    );
    expect(button('Zustellprotokoll', view.host)).not.toBeNull();
    view.unmount();
  });
});
