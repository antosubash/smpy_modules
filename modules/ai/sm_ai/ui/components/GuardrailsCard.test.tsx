// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { GuardrailValues } from '../utils/api';
import { GuardrailsCard } from './GuardrailsCard';

// `@simple-module-py/ui` is compiled against a global `React`.
(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const defaults: GuardrailValues = {
  agent_max_requests: 12,
  agent_max_tokens: 32000,
  agent_request_timeout_seconds: 120,
  thread_retention_days: 90,
  usage_retention_days: 90,
  max_attachment_bytes: 4194304,
  max_attachments_per_turn: 4,
};

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event('input', { bubbles: true }));
}

describe('GuardrailsCard', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
  });

  async function mount(values: GuardrailValues = defaults, onChange = vi.fn(), busy = false) {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(<GuardrailsCard values={values} busy={busy} onChange={onChange} />);
    });
    return { onChange };
  }

  it('renders all seven guardrail inputs with current values', async () => {
    await mount();
    expect(host?.querySelector<HTMLInputElement>('#ai-guardrail-max-requests')?.value).toBe('12');
    expect(host?.querySelector<HTMLInputElement>('#ai-guardrail-max-tokens')?.value).toBe('32000');
    expect(host?.querySelector<HTMLInputElement>('#ai-guardrail-timeout-seconds')?.value).toBe(
      '120',
    );
    expect(host?.querySelector<HTMLInputElement>('#ai-guardrail-retention-days')?.value).toBe('90');
    expect(host?.querySelector<HTMLInputElement>('#ai-guardrail-usage-retention-days')?.value).toBe(
      '90',
    );
    expect(host?.querySelector<HTMLInputElement>('#ai-guardrail-max-attachment-bytes')?.value).toBe(
      '4194304',
    );
    expect(
      host?.querySelector<HTMLInputElement>('#ai-guardrail-max-attachments-per-turn')?.value,
    ).toBe('4');
  });

  it('clamps edited values to each field minimum', async () => {
    const { onChange } = await mount();
    const maxReq = host?.querySelector<HTMLInputElement>('#ai-guardrail-max-requests');
    expect(maxReq).not.toBeNull();
    await act(async () => {
      if (maxReq) setInputValue(maxReq, '0');
    });
    expect(onChange).toHaveBeenCalledWith({ ...defaults, agent_max_requests: 1 });

    const retention = host?.querySelector<HTMLInputElement>('#ai-guardrail-retention-days');
    expect(retention).not.toBeNull();
    await act(async () => {
      if (retention) setInputValue(retention, '0');
    });
    expect(onChange).toHaveBeenCalledWith({ ...defaults, thread_retention_days: 0 });
  });

  it('disables inputs while busy', async () => {
    await mount(defaults, vi.fn(), true);
    const inputs = Array.from(host?.querySelectorAll<HTMLInputElement>('input') ?? []);
    expect(inputs.length).toBe(7);
    expect(inputs.every((i) => i.disabled)).toBe(true);
  });
});
