// @vitest-environment happy-dom
import { act, createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { campaign } from '../../../hooks/campaignFixture';
import { type DraftMetaSync, useCampaignEditor } from '../../../hooks/useCampaignEditor';
import { api } from '../../../utils/api';
import type { Block } from '../../../utils/types';
import { registerSuggestField } from '../aiRegistry';
import { CampaignMeta, sanitizeHeaderInput } from '../CampaignMeta';

vi.mock('../../../utils/api', async (original) => ({
  ...(await original<typeof import('../../../utils/api')>()),
  api: { getCampaign: vi.fn(), patchCampaign: vi.fn(), refreshCard: vi.fn() },
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let latestEditor: ReturnType<typeof useCampaignEditor>;
function EditorHarness() {
  latestEditor = useCampaignEditor(7);
  return null;
}

describe('CampaignMeta AI suggestion sanitization and draft sync', () => {
  let root: ReturnType<typeof createRoot>;

  beforeEach(() => {
    registerSuggestField(undefined);
  });

  afterEach(() => {
    if (root) act(() => root.unmount());
    document.body.innerHTML = '';
    registerSuggestField(undefined);
  });

  it('normalizes newlines and control characters when accepting a suggestion', async () => {
    expect(sanitizeHeaderInput('First line\r\nSecond line\u2028Third\x00')).toBe(
      'First line Second line Third',
    );

    registerSuggestField(({ field, onApply }) =>
      createElement(
        'button',
        {
          type: 'button',
          'data-testid': `fake-suggest-${field}`,
          onClick: () => onApply('First line\nSecond line\r\nThird'),
        },
        'Apply',
      ),
    );

    const onChange = vi.fn();
    root = createRoot(document.body.appendChild(document.createElement('div')));
    await act(async () =>
      root.render(
        createElement(CampaignMeta, {
          campaign: campaign(1),
          readOnly: false,
          body: [{ type: 'Heading', props: { id: 'h1', text: 'Body' } }],
          onChange,
        }),
      ),
    );

    await act(async () => {
      document.querySelector<HTMLButtonElement>('[data-testid="fake-suggest-subject"]')?.click();
    });

    expect(onChange).toHaveBeenCalledWith({ subject: 'First line Second line Third' });
    const inputs = [...document.querySelectorAll<HTMLInputElement>('input')];
    expect(inputs[1].value).toBe('First line Second line Third');
  });

  it('preserves unfinished name/reply-to edits when metaSync applies draft subject/preheader', async () => {
    const onChange = vi.fn();
    const detail = campaign(1);
    root = createRoot(document.body.appendChild(document.createElement('div')));

    const renderMeta = (metaSync: DraftMetaSync | null) =>
      act(async () =>
        root.render(
          createElement(CampaignMeta, {
            campaign: detail,
            readOnly: false,
            metaSync,
            onChange,
          }),
        ),
      );

    await renderMeta(null);
    const inputs = [...document.querySelectorAll<HTMLInputElement>('input')];
    const [nameInput, subjectInput, preheaderInput, , replyToInput] = inputs;

    // Simulate unfinished edits in name and reply-to (invalid reply-to not yet saved).
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
      setter?.call(nameInput, 'Unfinished Name');
      nameInput.dispatchEvent(new Event('input', { bubbles: true }));
      setter?.call(replyToInput, 'incomplete@');
      replyToInput.dispatchEvent(new Event('input', { bubbles: true }));
    });

    // Apply AI draft subject/preheader via metaSync without remounting CampaignMeta.
    await renderMeta({ seq: 1, subject: 'Draft Subject', preheader: 'Draft Preheader' });

    expect(nameInput.value).toBe('Unfinished Name');
    expect(replyToInput.value).toBe('incomplete@');
    expect(subjectInput.value).toBe('Draft Subject');
    expect(preheaderInput.value).toBe('Draft Preheader');
  });

  it('applyDraft bumps canvasKey without bumping reloadKey or dropping audienceUnfinished', async () => {
    vi.mocked(api.getCampaign).mockResolvedValue(campaign(2));

    root = createRoot(document.body.appendChild(document.createElement('div')));
    await act(async () => root.render(createElement(EditorHarness)));

    const initialReloadKey = latestEditor.reloadKey;
    const initialCanvasKey = latestEditor.canvasKey;

    await act(async () => {
      latestEditor.holdAudience(true);
    });
    expect(latestEditor.audienceUnfinished).toBe(true);

    const blocks: Block[] = [{ type: 'Heading', props: { id: 'h1', text: 'Digest' } }];
    await act(async () => {
      latestEditor.applyDraft(blocks, { subject: 'Digest Subject', preheader: 'Digest Preheader' });
    });

    expect(latestEditor.reloadKey).toBe(initialReloadKey);
    expect(latestEditor.canvasKey).toBe(initialCanvasKey + 1);
    expect(latestEditor.audienceUnfinished).toBe(true);
    expect(latestEditor.metaSync).toEqual({
      seq: 1,
      subject: 'Digest Subject',
      preheader: 'Digest Preheader',
    });
  });

  it('clears metaSync on card refresh so remounted CampaignMeta keeps manual edits', async () => {
    const base = campaign(2);
    vi.mocked(api.getCampaign).mockResolvedValue(base);
    vi.mocked(api.patchCampaign).mockResolvedValue({
      ...base,
      revision: 3,
      subject: 'Manually Edited Subject',
      preheader: 'Digest Preheader',
      body: [
        { type: 'ArticleCard', props: { id: 'card1', source_id: 1, title: 'Old', url: '/a' } },
      ],
    });
    vi.mocked(api.refreshCard).mockResolvedValue({
      ...base,
      revision: 4,
      subject: 'Manually Edited Subject',
      preheader: 'Digest Preheader',
      body: [
        { type: 'ArticleCard', props: { id: 'card1', source_id: 1, title: 'New', url: '/a' } },
      ],
    });

    root = createRoot(document.body.appendChild(document.createElement('div')));
    await act(async () => root.render(createElement(EditorHarness)));

    // 1. Accept AI draft
    await act(async () => {
      latestEditor.applyDraft(
        [{ type: 'ArticleCard', props: { id: 'card1', source_id: 1, title: 'Old', url: '/a' } }],
        { subject: 'AI Draft Subject', preheader: 'Digest Preheader' },
      );
    });
    expect(latestEditor.metaSync?.subject).toBe('AI Draft Subject');

    // 2. Manually edit subject, then trigger card refresh (which bumps reloadKey via bumpAll)
    await act(async () => {
      latestEditor.saveMeta({ subject: 'Manually Edited Subject' });
    });
    await act(async () => {
      await latestEditor.refresh('card1');
    });

    // 3. metaSync must be cleared so remounting CampaignMeta shows the manual edit, not AI draft
    expect(latestEditor.metaSync).toBeNull();
    expect(latestEditor.campaign?.subject).toBe('Manually Edited Subject');

    // Mount CampaignMeta with the post-refresh props to verify rendered input value
    act(() => root.unmount());
    document.body.innerHTML = '';
    root = createRoot(document.body.appendChild(document.createElement('div')));
    await act(async () =>
      root.render(
        createElement(CampaignMeta, {
          key: latestEditor.reloadKey,
          campaign: latestEditor.campaign as NonNullable<typeof latestEditor.campaign>,
          readOnly: false,
          metaSync: latestEditor.metaSync,
          onChange: () => {},
        }),
      ),
    );
    const subjectInput = document.querySelectorAll<HTMLInputElement>('input')[1];
    expect(subjectInput.value).toBe('Manually Edited Subject');
  });
});
