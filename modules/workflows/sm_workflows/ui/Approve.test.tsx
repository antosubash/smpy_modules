// @vitest-environment happy-dom
import { updateI18n } from '@simple-module-py/i18n';
import { act } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import de from '../locales/de.json';
import type { ApproveProps } from './utils/types';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());
vi.mock('@simple-module-py/ui/layouts/AuthenticatedLayout', () => ({
  AuthenticatedLayout: ({ children }: { children: unknown }) => children,
}));

const { button, clearRemembered, click, flush, flat, mount, router, setValue, stubFetch } =
  await import('./page-test-support');
const { default: Approve } = await import('../pages/Approve');

const URL_ = '/api/workflows/approve';

function valid(overrides: Partial<Extract<ApproveProps, { ready: true }>> = {}): ApproveProps {
  return {
    valid: true,
    ready: true,
    token: 'tok+/=',
    wait: {
      name: 'approval',
      expires_at: '2026-12-07T10:00:00+00:00',
      binding: { user: false, role: 'admin' },
    },
    run: {
      id: 'r1',
      name: 'demo.approval',
      version: 1,
      created_at: '2026-12-04T10:00:00+00:00',
      initiator_user_id: 'u-1',
      initiator_name: null,
      input: { order: 17 },
    },
    can: { view: true },
    ...overrides,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  clearRemembered();
  updateI18n({ locale: 'en', messages: {} });
  document.body.innerHTML = '';
});

describe('Approve', () => {
  it('shows the request details, the input and both buttons', async () => {
    const view = await mount(<Approve {...valid()} />);
    const text = view.host.textContent ?? '';
    expect(text).toContain('demo.approval');
    expect(text).toContain('approval');
    expect(text).toContain('Role admin');
    expect(text).toContain('"order": 17');
    expect(button('Approve', view.host)).not.toBeNull();
    expect(button('Reject', view.host)).not.toBeNull();
    expect(view.host.querySelector('a[href="/admin/workflows/r1"]')).not.toBeNull();
    view.unmount();
  });

  it('has no "View run" link without workflows.view', async () => {
    const view = await mount(<Approve {...valid({ can: { view: false } })} />);
    expect(view.host.querySelector('a[href="/admin/workflows/r1"]')).toBeNull();
    view.unmount();
  });

  it('renders one message for an invalid link', async () => {
    const view = await mount(<Approve valid={false} />);
    expect(view.host.textContent).toContain('This link is no longer valid');
    expect(button('Approve', view.host)).toBeNull();
    expect(view.host.querySelector('textarea')).toBeNull();
    expect(view.host.querySelector('a[href="/admin/workflows/inbox"]')).not.toBeNull();
    view.unmount();
  });

  it('posts the token and note, then says the answer was delivered', async () => {
    const calls = stubFetch({ [`POST ${URL_}`]: [200, { result: 'delivered' }] });
    const view = await mount(<Approve {...valid()} />);
    const note = view.host.querySelector('textarea');
    if (!note) throw new Error('no note field');
    await setValue(note, '  looks good ');
    await click(button('Approve', view.host));
    await flush();
    expect(calls).toEqual([
      { url: URL_, method: 'POST', body: { token: 'tok+/=', approved: true, note: 'looks good' } },
    ]);
    expect(view.host.textContent).toContain('Your answer was delivered.');
    expect(button('Approve', view.host)).toBeNull();
    // The token is spent: reloading would only show "no longer valid".
    expect(router.reload).not.toHaveBeenCalled();
    view.unmount();
  });

  it('rejects with approved=false and reports a closed wait', async () => {
    const calls = stubFetch({ [`POST ${URL_}`]: [200, { result: 'not_found' }] });
    const view = await mount(<Approve {...valid()} />);
    await click(button('Reject', view.host));
    await flush();
    expect(calls[0]?.body).toEqual({ token: 'tok+/=', approved: false });
    expect(view.host.querySelector('[role="alert"]')?.textContent).toContain('no longer open');
    // The token can never succeed again: no second try.
    expect(button('Approve', view.host)).toBeNull();
    expect(button('Reject', view.host)).toBeNull();
    view.unmount();
  });

  it('shows a failure and keeps the form', async () => {
    stubFetch({ [`POST ${URL_}`]: [500, { detail: 'boom' }] });
    const view = await mount(<Approve {...valid()} />);
    await click(button('Approve', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')).not.toBeNull();
    expect(button('Approve', view.host)).not.toBeNull();
    view.unmount();
  });

  it('shows the not-ready state with a Reload button, and no form', async () => {
    const view = await mount(<Approve valid ready={false} />);
    expect(view.host.textContent).toContain("This request isn't ready yet");
    expect(button('Approve', view.host)).toBeNull();
    expect(view.host.querySelector('textarea')).toBeNull();
    await click(button('Reload', view.host));
    expect(router.reload).toHaveBeenCalled();
    view.unmount();
  });

  it('turns into the not-ready state when the answer is not ready', async () => {
    stubFetch({ [`POST ${URL_}`]: [200, { result: 'not_ready' }] });
    const view = await mount(<Approve {...valid()} />);
    await click(button('Approve', view.host));
    await flush();
    expect(view.host.textContent).toContain("This request isn't ready yet");
    await click(button('Reload', view.host));
    expect(router.reload).toHaveBeenCalled();
    // Still not ready until the fresh props arrive.
    expect(view.host.textContent).toContain("This request isn't ready yet");
    const options = router.reload.mock.calls[0]?.[0] as { onSuccess?: () => void } | undefined;
    await act(async () => options?.onSuccess?.());
    expect(button('Approve', view.host)).not.toBeNull();
    view.unmount();
  });

  it('shows the initiator name, falling back to the id', async () => {
    const named = valid();
    if (!named.valid || !named.ready) throw new Error('fixture');
    const view = await mount(
      <Approve {...valid({ run: { ...named.run, initiator_name: 'Ada' } })} />,
    );
    expect(view.host.textContent).toContain('Ada');
    expect(view.host.textContent).not.toContain('u-1');
    view.unmount();
    const plain = await mount(<Approve {...valid()} />);
    expect(plain.host.textContent).toContain('u-1');
    plain.unmount();
  });

  it('shows a counter and the note-too-long message on a 422', async () => {
    stubFetch({ [`POST ${URL_}`]: [422, { detail: 'too long' }] });
    const view = await mount(<Approve {...valid()} />);
    expect(view.host.textContent).toContain('0 / 2000');
    await click(button('Approve', view.host));
    await flush();
    expect(view.host.querySelector('[role="alert"]')?.textContent).toContain('2000 characters');
    expect(button('Approve', view.host)).not.toBeNull();
    view.unmount();
  });

  it('shows an answered state instead of "Waiting for" once answered', async () => {
    stubFetch({ [`POST ${URL_}`]: [200, { result: 'delivered' }] });
    const view = await mount(<Approve {...valid()} />);
    expect(view.host.textContent).toContain('Waiting for');
    await click(button('Approve', view.host));
    await flush();
    expect(view.host.textContent).not.toContain('Waiting for');
    expect(view.host.textContent).toContain('Answered');
    view.unmount();
  });

  it('keeps the answered state when restored from history after navigating back', async () => {
    stubFetch({ [`POST ${URL_}`]: [200, { result: 'delivered' }] });
    const first = await mount(<Approve {...valid()} />);
    await click(button('Approve', first.host));
    await flush();
    first.unmount();

    // Going Back remounts Approve with the same cached props; useRemember restores the answer.
    const back = await mount(<Approve {...valid()} />);
    expect(back.host.textContent).toContain('Your answer was delivered.');
    expect(back.host.textContent).toContain('Answered');
    expect(button('Approve', back.host)).toBeNull();
    expect(back.host.querySelector('textarea')).toBeNull();
    back.unmount();
  });

  it('reloads on bfcache pageshow when unanswered, but not once answered', async () => {
    stubFetch({ [`POST ${URL_}`]: [200, { result: 'delivered' }] });
    const view = await mount(<Approve {...valid()} />);
    await act(async () => {
      const event = new Event('pageshow') as PageTransitionEvent;
      Object.defineProperty(event, 'persisted', { value: true });
      window.dispatchEvent(event);
    });
    expect(router.reload).toHaveBeenCalledTimes(1);

    await click(button('Approve', view.host));
    await flush();
    await act(async () => {
      const event = new Event('pageshow') as PageTransitionEvent;
      Object.defineProperty(event, 'persisted', { value: true });
      window.dispatchEvent(event);
    });
    expect(router.reload).toHaveBeenCalledTimes(1);
    view.unmount();
  });

  it('reloads on bfcache pageshow from not-ready states and clears local notReady', async () => {
    const initial = await mount(<Approve valid ready={false} />);
    await act(async () => {
      const event = new Event('pageshow') as PageTransitionEvent;
      Object.defineProperty(event, 'persisted', { value: true });
      window.dispatchEvent(event);
    });
    expect(router.reload).toHaveBeenCalledTimes(1);
    initial.unmount();

    router.reload.mockImplementationOnce((opts?: { onSuccess?: () => void }) => {
      opts?.onSuccess?.();
    });
    stubFetch({ [`POST ${URL_}`]: [200, { result: 'not_ready' }] });
    const view = await mount(<Approve {...valid()} />);
    await click(button('Approve', view.host));
    await flush();
    expect(view.host.textContent).toContain("This request isn't ready yet");
    await act(async () => {
      const event = new Event('pageshow') as PageTransitionEvent;
      Object.defineProperty(event, 'persisted', { value: true });
      window.dispatchEvent(event);
    });
    expect(button('Approve', view.host)).not.toBeNull();
    view.unmount();
  });

  it('scopes remembered answer state per token across visits', async () => {
    stubFetch({ [`POST ${URL_}`]: [200, { result: 'delivered' }] });
    const view = await mount(<Approve {...valid({ token: 'tok-a' })} />);
    await click(button('Approve', view.host));
    await flush();
    expect(view.host.textContent).toContain('Your answer was delivered.');

    await view.rerender(<Approve {...valid({ token: 'tok-b' })} />);
    expect(button('Approve', view.host)).not.toBeNull();
    expect(view.host.textContent).not.toContain('Your answer was delivered.');
    view.unmount();
  });

  it('speaks German', async () => {
    updateI18n({ locale: 'de', messages: flat(de, 'workflows') });
    const view = await mount(<Approve {...valid()} />);
    expect(button('Genehmigen', view.host)).not.toBeNull();
    expect(button('Ablehnen', view.host)).not.toBeNull();
    view.unmount();
    const invalid = await mount(<Approve valid={false} />);
    expect(invalid.host.textContent).toContain('Dieser Link ist nicht mehr gültig');
    invalid.unmount();
    const early = await mount(<Approve valid ready={false} />);
    expect(early.host.textContent).toContain('noch nicht bereit');
    expect(button('Neu laden', early.host)).not.toBeNull();
    early.unmount();
  });
});
