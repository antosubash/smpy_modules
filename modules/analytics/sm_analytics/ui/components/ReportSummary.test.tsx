// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import '../../ai-extensions';
import type { Filters } from '../utils/types';
import {
  ReportSummaryButton,
  ReportSummaryPanel,
  registerReportSummary,
  useReportSummary,
} from './ReportSummary';
import { ReportSummaryAiButton, ReportSummaryAiPanel } from './ReportSummaryAi';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let pageProps: { ai?: { chat?: boolean; fast?: boolean; vision?: boolean; embedding?: boolean } } =
  {};

vi.mock('@inertiajs/react', () => ({
  usePage: () => ({ props: pageProps }),
}));

const baseFilters: Filters = {
  start: '2026-11-02',
  end: '2026-11-08',
  path: '/pricing',
  event: '',
  country: '__unknown__',
  region: '',
  city: '',
};

function Harness({
  propertyId = 'prop-1',
  filters = baseFilters,
  disabled = false,
}: {
  propertyId?: string;
  filters?: Filters;
  disabled?: boolean;
}) {
  const state = useReportSummary(propertyId, filters);
  return (
    <div>
      <ReportSummaryButton
        loading={state.loading}
        disabled={disabled}
        onGenerate={state.generate}
      />
      <ReportSummaryPanel state={state} />
    </div>
  );
}

describe('ReportSummary', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  beforeEach(() => {
    registerReportSummary({
      Button: ReportSummaryAiButton,
      Panel: ReportSummaryAiPanel,
    });
  });

  afterEach(async () => {
    await act(async () => root?.unmount());
    host?.remove();
    pageProps = {};
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  async function mount(node: React.ReactElement) {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(node);
    });
  }

  it('renders nothing when the optional AI extension is not registered', async () => {
    registerReportSummary(null);
    pageProps = { ai: { chat: true, fast: true, vision: false, embedding: false } };
    await mount(<Harness />);
    expect(host?.querySelector('[data-testid="analytics-summarise-button"]')).toBeNull();
    expect(host?.querySelector('[data-testid="analytics-summary-panel"]')).toBeNull();
  });

  it('hides the Summarise control when AI is unavailable or unconfigured', async () => {
    pageProps = {};
    await mount(<Harness />);
    expect(host?.querySelector('[data-testid="analytics-summarise-button"]')).toBeNull();
    expect(host?.querySelector('[data-testid="analytics-summary-panel"]')).toBeNull();

    pageProps = { ai: { chat: false, fast: false, vision: false, embedding: false } };
    await act(async () => {
      root?.render(<Harness />);
    });
    expect(host?.querySelector('[data-testid="analytics-summarise-button"]')).toBeNull();
  });

  it('posts filters to the summary endpoint, renders the summary, regenerates, dismisses, and clears on filter change', async () => {
    pageProps = { ai: { chat: true, fast: true, vision: false, embedding: false } };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json({
          summary: 'Traffic rose 40% over the previous week.',
          model: 'fast-model',
          period: { start: '2026-11-02', end: '2026-11-08' },
          previous_period: { start: '2026-10-26', end: '2026-11-01' },
        }),
      )
      .mockResolvedValueOnce(
        Response.json({
          summary: 'Updated summary text.',
          model: 'fast-model',
          period: { start: '2026-11-02', end: '2026-11-08' },
          previous_period: null,
        }),
      );
    vi.stubGlobal('fetch', fetchMock);

    await mount(<Harness />);
    const button = host?.querySelector<HTMLButtonElement>(
      '[data-testid="analytics-summarise-button"]',
    );
    expect(button).not.toBeNull();
    expect(button?.textContent).toContain('Summarise');

    await act(async () => {
      button?.click();
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/analytics/properties/prop-1/report/summary');
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body)).toEqual({
      start: '2026-11-02',
      end: '2026-11-08',
      path: '/pricing',
      country: '',
      locale: 'en',
    });

    const panel = host?.querySelector('[data-testid="analytics-summary-panel"]');
    expect(panel?.textContent).toContain('Traffic rose 40% over the previous week.');
    expect(panel?.textContent).toContain(
      '2026-11-02 – 2026-11-08 compared with 2026-10-26 – 2026-11-01',
    );

    const regen = host?.querySelector<HTMLButtonElement>(
      '[data-testid="analytics-summary-regenerate"]',
    );
    await act(async () => {
      regen?.click();
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(host?.querySelector('[data-testid="analytics-summary-panel"]')?.textContent).toContain(
      'Updated summary text.',
    );

    await act(async () => {
      root?.render(<Harness filters={{ ...baseFilters, path: '/docs' }} />);
    });
    expect(host?.querySelector('[data-testid="analytics-summary-panel"]')).toBeNull();

    fetchMock.mockResolvedValueOnce(
      Response.json({
        summary: 'Another summary.',
        model: 'fast-model',
        period: { start: '2026-11-02', end: '2026-11-08' },
        previous_period: null,
      }),
    );
    await act(async () => {
      host?.querySelector<HTMLButtonElement>('[data-testid="analytics-summarise-button"]')?.click();
    });
    expect(host?.querySelector('[data-testid="analytics-summary-panel"]')).not.toBeNull();
    await act(async () => {
      host?.querySelector<HTMLButtonElement>('[data-testid="analytics-summary-dismiss"]')?.click();
    });
    expect(host?.querySelector('[data-testid="analytics-summary-panel"]')).toBeNull();
  });

  it('re-enables Summarise when a pending request is cancelled by switching filters and returning', async () => {
    pageProps = { ai: { chat: true, fast: true, vision: false, embedding: false } };
    let resolveFirst: ((response: Response) => void) | undefined;
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(
        () =>
          new Promise<Response>((resolve) => {
            resolveFirst = resolve;
          }),
      )
      .mockResolvedValueOnce(
        Response.json({
          summary: 'Fresh summary after return.',
          model: 'fast-model',
          period: { start: '2026-11-02', end: '2026-11-08' },
          previous_period: null,
        }),
      );
    vi.stubGlobal('fetch', fetchMock);

    await mount(<Harness filters={baseFilters} />);
    await act(async () => {
      host?.querySelector<HTMLButtonElement>('[data-testid="analytics-summarise-button"]')?.click();
    });
    expect(
      host?.querySelector<HTMLButtonElement>('[data-testid="analytics-summarise-button"]')
        ?.disabled,
    ).toBe(true);

    // Switch to filters B while the first request is still pending.
    await act(async () => {
      root?.render(<Harness filters={{ ...baseFilters, path: '/docs' }} />);
    });
    // Switch back to filters A; button must not be stuck in loading state.
    await act(async () => {
      root?.render(<Harness filters={baseFilters} />);
    });
    const button = host?.querySelector<HTMLButtonElement>(
      '[data-testid="analytics-summarise-button"]',
    );
    expect(button?.disabled).toBe(false);
    expect(button?.getAttribute('aria-busy')).toBeNull();

    // Settling the aborted first request must not corrupt state.
    await act(async () => {
      resolveFirst?.(
        Response.json({
          summary: 'Stale summary.',
          model: 'fast-model',
          period: { start: '2026-11-02', end: '2026-11-08' },
          previous_period: null,
        }),
      );
    });
    expect(host?.querySelector('[data-testid="analytics-summary-panel"]')).toBeNull();

    // Clicking Summarise now triggers a fresh request and renders the new summary.
    await act(async () => {
      button?.click();
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(host?.querySelector('[data-testid="analytics-summary-panel"]')?.textContent).toContain(
      'Fresh summary after return.',
    );
  });

  it('renders AiQuotaError for 402 quota_exceeded and 503 ai_not_configured responses', async () => {
    pageProps = { ai: { chat: true, fast: true, vision: false, embedding: false } };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json(
          {
            detail: 'quota_exceeded',
            meter: 'ai.requests',
            used: 100,
            limit: 100,
            requested: 1,
            resets_at: null,
          },
          { status: 402 },
        ),
      )
      .mockResolvedValueOnce(Response.json({ detail: 'ai_not_configured' }, { status: 503 }));
    vi.stubGlobal('fetch', fetchMock);

    await mount(<Harness />);
    await act(async () => {
      host?.querySelector<HTMLButtonElement>('[data-testid="analytics-summarise-button"]')?.click();
    });

    const quotaAlert = host?.querySelector('[data-testid="analytics-summary-error"]');
    expect(quotaAlert).not.toBeNull();
    expect(quotaAlert?.getAttribute('data-ai-error-code')).toBe('quota_exceeded');

    await act(async () => {
      host?.querySelector<HTMLButtonElement>('[data-testid="analytics-summarise-button"]')?.click();
    });

    const configAlert = host?.querySelector('[data-testid="analytics-summary-error"]');
    expect(configAlert?.getAttribute('data-ai-error-code')).toBe('ai_not_configured');
  });
});
