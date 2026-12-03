// @vitest-environment happy-dom
import { configureI18n } from '@simple-module-py/i18n';
import { afterEach, describe, expect, it, vi } from 'vitest';

import de from '../../locales/de.json';
import en from '../../locales/en.json';
import { item, LIST, open } from './reviewSupport';

vi.mock('@inertiajs/react', async () => (await import('./support')).inertiaMock());
vi.mock('sonner', () => ({ toast: Object.assign(vi.fn(), { error: vi.fn() }) }));

afterEach(() => vi.unstubAllGlobals());

describe('review output (QA retest 2, R2-REVIEW-LABEL)', () => {
  it('names the output by its prompt, not its id', async () => {
    const { view } = await open({ [LIST]: { items: [item(1)], next_cursor: null } });
    const titles = view.all('[data-testid="images-result-title"]').map((n) => n.textContent);
    expect(titles.length).toBeGreaterThan(0);
    expect(titles.every((x) => x === 'count')).toBe(true); // reviewSupport's prompt_name
    expect(view.find('[data-testid="images-result-title"]')?.getAttribute('title')).toBe('p1');
    await view.unmount();
  });

  it('localizes built-in caption step labels in the review panel', async () => {
    const captionItem = {
      ...item(2),
      prompt_id: null,
      step: 'caption',
      prompt_name: 'Caption',
      result_data: { caption: 'Ein rotes Dach.' },
    };
    configureI18n({
      locale: 'de',
      messages: { 'images.review.steps.caption': de.review.steps.caption },
    });
    try {
      const { view } = await open({ [LIST]: { items: [captionItem], next_cursor: null } });
      const titles = view.all('[data-testid="images-result-title"]').map((n) => n.textContent);
      expect(titles).toEqual(['Bildbeschreibung']);
      expect(view.find('[data-testid="images-review-panel"] header')?.textContent).toContain(
        'Bildbeschreibung',
      );
      await view.unmount();
    } finally {
      configureI18n({
        locale: 'en',
        messages: { 'images.review.steps.caption': en.review.steps.caption },
      });
    }
  });
});
