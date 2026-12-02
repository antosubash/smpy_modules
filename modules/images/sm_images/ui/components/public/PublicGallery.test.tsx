// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest';

import { flush } from '../../page-tests/support';
import { click, mount } from '../../page-tests/test-dom';
import { PublicGallery } from './PublicGallery';

afterEach(() => vi.unstubAllGlobals());

const tile = (id: string, alt: string | null = null) => ({
  id,
  width: 8,
  height: 8,
  thumb_url: `/t/${id}`,
  display_url: `/d/${id}`,
  alt,
});

describe('PublicGallery load more', () => {
  it('aborts a pending page when the slug changes', async () => {
    const signals: { url: string; signal?: AbortSignal | null }[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        signals.push({ url, signal: init?.signal });
        if (url.includes('cursor=more')) return new Promise(() => {}); // never answers
        return Promise.resolve(
          new Response(JSON.stringify({ items: [tile('a')], next_cursor: 'more' }), {
            status: 200,
          }),
        );
      }),
    );
    const view = await mount(<PublicGallery slug="one" name="One" />);
    await flush();
    await click(view.find('[data-testid="images-public-more"]'));
    const pending = signals.find((s) => s.url.includes('cursor=more'));
    expect(pending?.signal).toBeDefined();
    expect(pending?.signal?.aborted).toBe(false);
    await view.render(<PublicGallery slug="two" name="Two" />);
    expect(pending?.signal?.aborted).toBe(true);
    await view.unmount();
  });
});

describe('PublicGallery load more twice', () => {
  it('reads a cursor once however often "load more" is clicked', async () => {
    let more = 0;
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => {
        if (String(input).includes('cursor=more')) {
          more += 1;
          return new Promise(() => {}); // still in flight for the second click
        }
        return Promise.resolve(
          new Response(JSON.stringify({ items: [tile('a')], next_cursor: 'more' }), {
            status: 200,
          }),
        );
      }),
    );
    const view = await mount(<PublicGallery slug="one" name="One" />);
    await flush();
    const button = view.find('[data-testid="images-public-more"]');
    await click(button);
    await click(button);
    expect(more).toBe(1);
    await view.unmount();
  });
});

describe('PublicGallery alt text', () => {
  it('uses accepted caption as alt text on tiles and lightbox, falling back when absent', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          new Response(
            JSON.stringify({
              items: [tile('a', 'A wooden bridge over a stream.'), tile('b', null)],
              next_cursor: null,
            }),
            { status: 200 },
          ),
        ),
      ),
    );
    const view = await mount(<PublicGallery slug="parks" name="Parks" />);
    await flush();

    const imgs = view.all<HTMLImageElement>('[data-testid="images-public-tile"] img');
    expect(imgs.map((img) => img.getAttribute('alt'))).toEqual([
      'A wooden bridge over a stream.',
      'Image 2 of Parks',
    ]);

    const tiles = view.all<HTMLButtonElement>('[data-testid="images-public-tile"]');
    await click(tiles[0]);
    expect(
      view.find<HTMLImageElement>('[data-testid="images-lightbox-image"]')?.getAttribute('alt'),
    ).toBe('A wooden bridge over a stream.');

    await click(view.find<HTMLButtonElement>('[data-testid="images-lightbox"] button'));
    await click(tiles[1]);
    expect(
      view.find<HTMLImageElement>('[data-testid="images-lightbox-image"]')?.getAttribute('alt'),
    ).toBe('Parks');

    await view.unmount();
  });

  it('fetches accepted caption alt text for a map-opened image not in loaded items', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/images/offpage')) {
          return Promise.resolve(
            new Response(JSON.stringify(tile('offpage', 'A lighthouse at dusk.')), { status: 200 }),
          );
        }
        if (url.endsWith('/images/no-caption')) {
          return Promise.resolve(
            new Response(JSON.stringify(tile('no-caption', null)), { status: 200 }),
          );
        }
        return Promise.resolve(
          new Response(JSON.stringify({ items: [tile('a', 'First tile.')], next_cursor: 'p2' }), {
            status: 200,
          }),
        );
      }),
    );

    const view = await mount(<PublicGallery slug="parks" name="Parks" openId="offpage" />);
    await flush();
    expect(
      view.find<HTMLImageElement>('[data-testid="images-lightbox-image"]')?.getAttribute('alt'),
    ).toBe('A lighthouse at dusk.');

    await view.render(<PublicGallery slug="parks" name="Parks" openId="no-caption" />);
    await flush();
    expect(
      view.find<HTMLImageElement>('[data-testid="images-lightbox-image"]')?.getAttribute('alt'),
    ).toBe('Parks');

    await view.unmount();
  });
});
