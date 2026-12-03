/**
 * Standalone bundle guard (#391): pagebuilder's pages and package root must
 * compile cleanly when `@simple-module-py/ai` is NOT installed.
 */
import { fileURLToPath } from 'node:url';
import { build } from 'vite';
import { expect, it } from 'vitest';

const entries = [
  fileURLToPath(new URL('../../../index.ts', import.meta.url)),
  fileURLToPath(new URL('../../../pages/MediaDetail.tsx', import.meta.url)),
  fileURLToPath(new URL('../../../pages/MediaLibrary.tsx', import.meta.url)),
];

it('builds pagebuilder media pages and package root without @simple-module-py/ai', async () => {
  const result = await build({
    configFile: false,
    logLevel: 'error',
    plugins: [
      {
        name: 'forbid-ai-package',
        enforce: 'pre',
        resolveId(source) {
          if (source === '@simple-module-py/ai' || source.startsWith('@simple-module-py/ai/')) {
            throw new Error(`Forbidden import of optional package: ${source}`);
          }
          if (!source.startsWith('.') && !source.startsWith('/')) {
            return { id: source, external: true };
          }
        },
      },
    ],
    build: {
      write: false,
      minify: false,
      rollupOptions: { input: entries },
    },
  });

  if (!('output' in result)) throw new Error('Expected a single bundle output');
  const chunks = result.output.filter((o) => o.type === 'chunk');
  expect(chunks.length).toBeGreaterThan(0);
});
