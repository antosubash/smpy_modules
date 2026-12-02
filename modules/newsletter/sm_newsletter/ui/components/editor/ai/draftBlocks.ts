/** Pure helpers for assembling and updating AI-drafted newsletter blocks. */

import type { Block } from '../../../utils/types';

/** Whether the body contains at least one block with textual content for AI prompts. */
export function hasBodyText(blocks: Block[]): boolean {
  for (const block of blocks) {
    const p = block.props;
    if (block.type === 'Heading' && typeof p.text === 'string' && p.text.trim()) return true;
    if (block.type === 'RichText' && typeof p.html === 'string') {
      const text = p.html.replace(/<[^>]*>/g, ' ').trim();
      if (text) return true;
    }
    if (
      (block.type === 'ArticleCard' || block.type === 'PageCard' || block.type === 'EventCard') &&
      ((typeof p.title === 'string' && p.title.trim()) ||
        (typeof p.excerpt === 'string' && p.excerpt.trim()))
    ) {
      return true;
    }
    if (block.type === 'Button' && typeof p.label === 'string' && p.label.trim()) return true;
    if (block.type === 'Image' && typeof p.alt === 'string' && p.alt.trim()) return true;
  }
  return false;
}

function escapeHtml(text: string): string {
  return text
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

/** Turn plain-text paragraphs into simple `<p>` HTML for a RichText block. */
export function introTextToHtml(intro: string): string {
  const paragraphs = intro
    .replace(/\r\n?/g, '\n')
    .split(/\n{2,}/)
    .map((p) => p.replace(/\n/g, ' ').trim())
    .filter(Boolean);
  return paragraphs.map((p) => `<p>${escapeHtml(p)}</p>`).join('');
}

/** Update the draft's RichText intro block to match the user's edited intro text. */
export function applyEditedIntro(blocks: Block[], editedIntro: string): Block[] {
  const html = introTextToHtml(editedIntro);
  const idx = blocks.findIndex((b) => b.type === 'RichText');
  if (!html) {
    return idx === -1 ? [...blocks] : blocks.filter((_, i) => i !== idx);
  }
  if (idx !== -1) {
    return blocks.map((b, i) => (i === idx ? { ...b, props: { ...b.props, html } } : b));
  }
  const introBlock: Block = {
    type: 'RichText',
    props: { id: `intro_${Date.now().toString(36)}`, html },
  };
  const insertAt = blocks[0]?.type === 'Heading' ? 1 : 0;
  return [...blocks.slice(0, insertAt), introBlock, ...blocks.slice(insertAt)];
}

/** Merge drafted blocks into the existing body, guaranteeing unique block ids. */
export function mergeDraftBlocks(
  existing: Block[],
  draft: Block[],
  mode: 'replace' | 'append',
): Block[] {
  if (mode === 'replace' || existing.length === 0) return draft;
  const used = new Set(existing.map((b) => b.props.id));
  const deduped = draft.map((block) => {
    let candidate = block.props.id;
    const base = block.props.id.slice(0, 56);
    let suffix = 1;
    while (used.has(candidate)) {
      candidate = `${base}_${suffix}`;
      suffix += 1;
    }
    used.add(candidate);
    return candidate === block.props.id
      ? block
      : { ...block, props: { ...block.props, id: candidate } };
  });
  return [...existing, ...deduped];
}
