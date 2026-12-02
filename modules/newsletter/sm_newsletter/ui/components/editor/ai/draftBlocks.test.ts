import { describe, expect, it } from 'vitest';

import type { Block } from '../../../utils/types';
import { applyEditedIntro, hasBodyText, introTextToHtml, mergeDraftBlocks } from './draftBlocks';

describe('mergeDraftBlocks', () => {
  it('increments suffix past existing collisions without infinite loop', () => {
    const existing: Block[] = [
      { type: 'Divider', props: { id: 'a' } },
      { type: 'Divider', props: { id: 'a_1' } },
    ];
    const incoming: Block[] = [
      { type: 'Divider', props: { id: 'a' } },
      { type: 'Divider', props: { id: 'a' } },
    ];
    const merged = mergeDraftBlocks(existing, incoming, 'append');
    expect(merged.map((b) => b.props.id)).toEqual(['a', 'a_1', 'a_2', 'a_3']);
  });

  it('replaces existing blocks in replace mode', () => {
    const existing: Block[] = [{ type: 'Divider', props: { id: 'old' } }];
    const incoming: Block[] = [{ type: 'Divider', props: { id: 'new' } }];
    expect(mergeDraftBlocks(existing, incoming, 'replace').map((b) => b.props.id)).toEqual(['new']);
  });
});

describe('draftBlocks helpers', () => {
  it('detects textual blocks vs layout-only blocks', () => {
    expect(hasBodyText([{ type: 'Spacer', props: { id: 's1', size: 'md' } }])).toBe(false);
    expect(hasBodyText([{ type: 'Heading', props: { id: 'h1', text: 'Hi' } }])).toBe(true);
  });

  it('escapes HTML and updates RichText intro block', () => {
    expect(introTextToHtml('Hello <b>world</b>\n\nSecond')).toBe(
      '<p>Hello &lt;b&gt;world&lt;/b&gt;</p><p>Second</p>',
    );
    const blocks: Block[] = [
      { type: 'Heading', props: { id: 'h1', text: 'Title' } },
      { type: 'RichText', props: { id: 'r1', html: '<p>Old</p>' } },
    ];
    const updated = applyEditedIntro(blocks, 'New intro');
    expect(updated[1].props.html).toBe('<p>New intro</p>');
  });
});
