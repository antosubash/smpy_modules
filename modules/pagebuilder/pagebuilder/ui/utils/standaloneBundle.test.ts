import { resolve } from 'node:path';
import { build } from 'vite';
import { describe, expect, it } from 'vitest';

const ROOT = resolve(import.meta.dirname, '../..');

describe('pagebuilder standalone bundle without @simple-module-py/ai', () => {
  it('bundles PageEditor and TranslationsPanel without resolving @simple-module-py/ai', async () => {
    const forbiddenHits: string[] = [];

    const output = await build({
      root: ROOT,
      logLevel: 'silent',
      build: {
        write: false,
        rollupOptions: {
          input: {
            editor: resolve(ROOT, 'pages/PageEditor.tsx'),
            translations: resolve(ROOT, 'ui/components/editor/TranslationsPanel.tsx'),
          },
          external: (id) => {
            if (id === '@simple-module-py/ai' || id.startsWith('@simple-module-py/ai/')) {
              return false;
            }
            return (
              !id.startsWith('.') &&
              !id.startsWith('/') &&
              !id.startsWith('\0') &&
              !id.startsWith('@/')
            );
          },
        },
      },
      plugins: [
        {
          name: 'forbid-sm-ai',
          enforce: 'pre',
          resolveId(source) {
            if (source === '@simple-module-py/ai' || source.startsWith('@simple-module-py/ai/')) {
              forbiddenHits.push(source);
              throw new Error(`Forbidden import of optional package: ${source}`);
            }
            return null;
          },
        },
      ],
    });

    expect(forbiddenHits).toEqual([]);
    expect(output).toBeDefined();
  }, 30_000);
});
