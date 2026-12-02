// @vitest-environment happy-dom
import { act, createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import en from '../../../locales/en.json';
import { campaign } from '../../hooks/campaignFixture';
import { api } from '../../utils/api';
import { HttpError } from '../../utils/http';
import { keilaApi } from '../../utils/keilaApi';
import type { KeilaSegment } from '../../utils/keilaTypes';
import { AudiencePicker } from './AudiencePicker';

vi.mock('../../utils/api', async (original) => ({
  ...(await original<typeof import('../../utils/api')>()),
  api: { listFields: vi.fn(), listSegments: vi.fn(), audienceCount: vi.fn() },
}));

vi.mock('../../utils/keilaApi', () => ({
  keilaApi: { listKeilaSegments: vi.fn() },
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const copy = en.audience;
const SEGMENTS: KeilaSegment[] = [
  { id: 'sgm_1', name: 'VIP Contacts', filter: null },
  { id: 'sgm_2', name: 'German Readers', filter: { lang: 'de' } },
];

describe('AudiencePicker (Keila mode)', () => {
  let root: ReturnType<typeof createRoot>;
  const onChange = vi.fn();
  const onUnfinished = vi.fn();

  beforeEach(() => {
    onChange.mockReset();
    onUnfinished.mockReset();
    vi.mocked(api.listFields).mockReset();
    vi.mocked(api.listSegments).mockReset();
    vi.mocked(api.audienceCount).mockReset();
    vi.mocked(keilaApi.listKeilaSegments).mockReset().mockResolvedValue({ items: SEGMENTS });
  });

  afterEach(() => {
    act(() => root.unmount());
    document.body.innerHTML = '';
  });

  async function render(audience = 'all', readOnly = false) {
    const host = document.body.appendChild(document.createElement('div'));
    root = createRoot(host);
    const c = { ...campaign(1), list_type_key: 'keila', audience };
    await act(async () =>
      root.render(createElement(AudiencePicker, { campaign: c, readOnly, onChange, onUnfinished })),
    );
  }

  const radio = (label: string) =>
    document.querySelector(`[role="radio"][id$="-${label}"]`) as HTMLButtonElement | null;
  const select = () => document.querySelector('select[id$="-segment-value"]') as HTMLSelectElement;

  it('loads Keila segments instead of records fields/segments', async () => {
    await render();
    expect(keilaApi.listKeilaSegments).toHaveBeenCalled();
    expect(api.listFields).not.toHaveBeenCalled();
    expect(api.listSegments).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain(copy.keila_all);
    expect(document.body.textContent).toContain(copy.keila_segment);
  });

  it('saves a chosen Keila segment as keila_segment:<id>', async () => {
    await render();
    await act(async () => radio('keila_segment')?.click());
    expect(onChange).not.toHaveBeenCalled();
    expect(onUnfinished).toHaveBeenLastCalledWith(true);

    await act(async () => {
      const el = select();
      el.value = 'sgm_1';
      el.dispatchEvent(new Event('change', { bubbles: true }));
    });
    expect(onChange).toHaveBeenCalledWith({ audience: 'keila_segment:sgm_1' });
    expect(onUnfinished).toHaveBeenLastCalledWith(false);
  });

  it('switches back to all contacts', async () => {
    await render('keila_segment:sgm_1');
    await act(async () => radio('all')?.click());
    expect(onChange).toHaveBeenCalledWith({ audience: 'all' });
  });

  it('warns when a saved Keila segment no longer exists', async () => {
    await render('keila_segment:sgm_deleted');
    expect(document.body.textContent).toContain(copy.keila_segment_missing);
  });

  it('shows an error rather than missing warning when Keila segments fail to load', async () => {
    vi.mocked(keilaApi.listKeilaSegments).mockRejectedValue(
      new HttpError('fail', 502, 'keila_unavailable'),
    );
    await render('keila_segment:sgm_1');
    expect(document.body.textContent).toContain(en.errors.keila_unavailable);
    expect(document.body.textContent).not.toContain(copy.keila_segment_missing);
  });

  it('is disabled when read-only', async () => {
    await render('keila_segment:sgm_1', true);
    expect(radio('all')?.disabled).toBe(true);
    expect(select().disabled).toBe(true);
  });
});
