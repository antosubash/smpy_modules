// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { UsageSummaryOut } from '../utils/api';
import { UsageTab } from './UsageTab';

// `@simple-module-py/ui` is compiled against a global `React`.
(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const sampleSummary: UsageSummaryOut = {
  days: 30,
  calls: 42,
  input_tokens: 18400,
  output_tokens: 6200,
  error_calls: 2,
  avg_latency_ms: 640,
  by_source: [
    {
      source: 'agent:assistant',
      calls: 30,
      input_tokens: 14000,
      output_tokens: 5000,
      error_calls: 1,
      avg_latency_ms: 710,
    },
    {
      source: 'images:classify',
      calls: 12,
      input_tokens: 4400,
      output_tokens: 1200,
      error_calls: 1,
      avg_latency_ms: 465,
    },
  ],
  by_model: [
    {
      model_name: 'claude-opus-5',
      tier: 'chat',
      calls: 42,
      input_tokens: 18400,
      output_tokens: 6200,
      error_calls: 2,
      avg_latency_ms: 640,
    },
  ],
  by_tenant: [
    {
      tenant_id: 'default',
      calls: 42,
      input_tokens: 18400,
      output_tokens: 6200,
      error_calls: 2,
      avg_latency_ms: 640,
    },
  ],
  by_day: [
    {
      day: '2026-12-02',
      calls: 42,
      input_tokens: 18400,
      output_tokens: 6200,
      error_calls: 2,
      avg_latency_ms: 640,
    },
  ],
};

describe('UsageTab', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
  });

  async function mount(fetcher: (days: number) => Promise<UsageSummaryOut>) {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(<UsageTab fetcher={fetcher} />);
    });
  }

  it('renders KPI cards and breakdown tables', async () => {
    const fetcher = vi.fn().mockResolvedValue(sampleSummary);
    await mount(fetcher);

    expect(fetcher).toHaveBeenCalledWith(30);
    const text = host?.textContent ?? '';
    expect(text).toContain('42');
    expect(text).toContain('640 ms');
    expect(text).toContain('agent:assistant');
    expect(text).toContain('images:classify');
    expect(text).toContain('claude-opus-5');
    expect(text).toContain('2026-12-02');
  });

  it('re-fetches when switching day range and clicking refresh', async () => {
    const fetcher = vi.fn().mockResolvedValue(sampleSummary);
    await mount(fetcher);

    const buttons = Array.from(host?.querySelectorAll('button') ?? []);
    const btn7 = buttons.find((b) => b.textContent?.includes('7'));
    expect(btn7).toBeDefined();
    await act(async () => {
      btn7?.click();
    });
    expect(fetcher).toHaveBeenLastCalledWith(7);

    const refresh = buttons.find((b) => b.textContent?.toLowerCase().includes('refresh'));
    expect(refresh).toBeDefined();
    await act(async () => {
      refresh?.click();
    });
    expect(fetcher).toHaveBeenCalledTimes(3);
  });

  it('renders empty state when calls is zero', async () => {
    const fetcher = vi.fn().mockResolvedValue({
      days: 30,
      calls: 0,
      input_tokens: 0,
      output_tokens: 0,
      error_calls: 0,
      avg_latency_ms: 0,
      by_source: [],
      by_model: [],
      by_tenant: [],
      by_day: [],
    });
    await mount(fetcher);
    expect(host?.textContent).toContain('No AI usage recorded');
  });

  it('renders error message when fetch fails', async () => {
    const fetcher = vi.fn().mockRejectedValue(new Error('network down'));
    await mount(fetcher);
    expect(host?.textContent).toContain('network down');
  });
});
