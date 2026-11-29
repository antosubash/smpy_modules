// @vitest-environment happy-dom
/**
 * MediaDeleteDialog (#452): checked delete refuses with 409 media_in_use,
 * lists both page references and sibling-module references (e.g. News
 * articles), and allows confirming a force-delete.
 */
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';

import en from '../../../locales/en.json';
import { HttpError } from '../../utils/request';
import { MediaDeleteDialog } from './MediaDeleteDialog';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;

async function flush(): Promise<void> {
  for (let i = 0; i < 6; i += 1) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

function renderDialog(onDelete: (options?: { force?: boolean }) => Promise<unknown>) {
  const host = document.createElement('div');
  document.body.append(host);
  root = createRoot(host);
  act(() => {
    root?.render(
      <MediaDeleteDialog
        assetName="hero.png"
        trigger={<button type="button">Open delete</button>}
        onDelete={onDelete}
      />,
    );
  });
}

function findButton(label: string): HTMLButtonElement | undefined {
  return Array.from(document.querySelectorAll('button')).find(
    (b) => b.textContent?.trim() === label,
  );
}

afterEach(() => {
  act(() => root?.unmount());
  root = null;
  document.body.replaceChildren();
});

describe('MediaDeleteDialog', () => {
  it('shows page and sibling news article references on 409 and allows force delete', async () => {
    const onDelete = vi.fn(async (options?: { force?: boolean }) => {
      if (!options?.force) {
        throw new HttpError(
          'Still used in 2 place(s): Home, Launch. Detach it there first.',
          409,
          'media_in_use',
          {
            code: 'media_in_use',
            pages: [
              { page_id: 1, title: 'Home', slug: 'home', status: 'published', draft_only: false },
            ],
            pages_total: 1,
            external_references: [
              {
                kind: 'news_article',
                id: 42,
                title: 'Launch announcement',
                url: '/admin/news/articles/42/edit',
                draft_only: false,
              },
            ],
            external_references_total: 1,
          },
        );
      }
    });

    renderDialog(onDelete);
    await flush();

    // Open the dialog.
    await act(async () => {
      findButton('Open delete')?.click();
    });
    await flush();

    // First click runs checked delete (force: false).
    await act(async () => {
      findButton(en.grid.delete)?.click();
    });
    await flush();

    expect(onDelete).toHaveBeenCalledTimes(1);
    expect(onDelete).toHaveBeenCalledWith({ force: false });

    const list = document.querySelector('[data-testid="media-in-use-list"]');
    expect(list).not.toBeNull();
    expect(list?.textContent).toContain('Home');
    expect(list?.textContent).toContain(en.usage.kind_page);
    expect(list?.textContent).toContain('Launch announcement');
    expect(list?.textContent).toContain(en.usage.kind_news_article);

    const links = Array.from(list?.querySelectorAll('a') ?? []).map((a) => a.getAttribute('href'));
    expect(links).toEqual(['/pagebuilder/1/edit', '/admin/news/articles/42/edit']);

    // Clicking "Delete anyway" retries with force: true and closes the dialog.
    const forceBtn = findButton(en.usage.force_delete);
    expect(forceBtn).toBeDefined();
    await act(async () => {
      forceBtn?.click();
    });
    await flush();

    expect(onDelete).toHaveBeenCalledTimes(2);
    expect(onDelete).toHaveBeenLastCalledWith({ force: true });
    expect(document.querySelector('[data-testid="media-in-use-list"]')).toBeNull();
  });
});
