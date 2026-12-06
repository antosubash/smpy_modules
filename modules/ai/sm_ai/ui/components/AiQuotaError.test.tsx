// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { parseAiError } from '../utils/quotaError';
import { AiQuotaError } from './AiQuotaError';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const QUOTA_BODY = {
  detail: 'quota_exceeded',
  meter: 'ai.requests',
  limit: 10,
  used: 10,
  requested: 1,
  resets_at: null,
};

describe('parseAiError', () => {
  it('parses an HTTP 402 quota_exceeded envelope with usage counts', () => {
    const parsed = parseAiError({ status: 402, body: QUOTA_BODY }, 'en');
    expect(parsed).toEqual({
      code: 'quota_exceeded',
      message: 'AI requests limit reached (10/10).',
      isQuota: true,
      meter: 'ai.requests',
      used: 10,
      limit: 10,
      resetsAt: null,
    });
  });

  it('parses AiCallError codes into localized messages', () => {
    expect(parseAiError({ detail: 'ai_not_configured' })).toMatchObject({
      code: 'ai_not_configured',
      isQuota: false,
      message: expect.stringContaining('not configured'),
    });
    expect(parseAiError({ code: 'invalid_output' })).toMatchObject({
      code: 'invalid_output',
      isQuota: false,
      message: expect.stringContaining('unexpected response'),
    });
    expect(parseAiError(new Error('ai_error'))).toMatchObject({
      code: 'ai_error',
      isQuota: false,
      message: expect.stringContaining('could not be completed'),
    });
  });

  it('preserves plain Error messages as unknown errors', () => {
    expect(parseAiError(new Error('Gateway timeout'))).toEqual({
      code: 'unknown',
      message: 'Gateway timeout',
      isQuota: false,
    });
  });
});

describe('AiQuotaError', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
  });

  async function mount(node: React.ReactElement) {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(node);
    });
  }

  it('renders nothing when error is null or empty', async () => {
    await mount(<AiQuotaError error={null} />);
    expect(host?.querySelector('[role="alert"]')).toBeNull();
  });

  it('renders an accessible alert for 402 quota_exceeded', async () => {
    await mount(<AiQuotaError error={{ status: 402, body: QUOTA_BODY }} />);
    const alert = host?.querySelector('[role="alert"]');
    expect(alert).not.toBeNull();
    expect(alert?.getAttribute('data-ai-error-code')).toBe('quota_exceeded');
    expect(alert?.textContent).toContain('AI quota reached');
    expect(alert?.textContent).toContain('AI requests limit reached (10/10).');
  });

  it('renders localized copy for ai_not_configured and supports dismiss', async () => {
    const onDismiss = vi.fn();
    await mount(
      <AiQuotaError
        error="ai_not_configured"
        action={<a href="/admin/ai/">Open AI settings</a>}
        onDismiss={onDismiss}
      />,
    );
    const alert = host?.querySelector('[role="alert"]');
    expect(alert?.getAttribute('data-ai-error-code')).toBe('ai_not_configured');
    expect(alert?.textContent).toContain('AI request failed');
    expect(alert?.textContent).toContain('Open AI settings');

    const dismissBtn = host?.querySelector<HTMLButtonElement>('button[aria-label="Dismiss"]');
    expect(dismissBtn).not.toBeNull();
    await act(async () => {
      dismissBtn?.click();
    });
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });
});
