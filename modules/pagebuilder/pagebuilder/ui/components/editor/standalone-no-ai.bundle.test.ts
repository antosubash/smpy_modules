import { resolve } from 'node:path';
import { build } from 'vite';
import { describe, expect, it } from 'vitest';

const ENTRY = resolve(__dirname, 'SeoSettingsPanel.tsx');

describe('pagebuilder standalone bundle without @simple-module-py/ai', () => {
  it('bundles SeoSettingsPanel without touching @simple-module-py/ai', async () => {
    const result = await build({
      logLevel: 'silent',
      build: {
        write: false,
        lib: {
          entry: ENTRY,
          formats: ['es'],
          fileName: 'seo-settings-panel',
        },
        rollupOptions: {
          external(id) {
            if (id === '@simple-module-py/ai' || id.startsWith('@simple-module-py/ai/')) {
              throw new Error(`Unexpected import of optional package: ${id}`);
            }
            return (
              id === 'react' ||
              id.startsWith('react/') ||
              id === 'react-dom' ||
              id.startsWith('@inertiajs/') ||
              id.startsWith('@simple-module-py/ui') ||
              id.startsWith('@simple-module-py/i18n') ||
              id === 'i18next' ||
              id === 'react-i18next' ||
              id === 'lucide-react'
            );
          },
        },
      },
    });
    expect(result).toBeDefined();
  });
});
