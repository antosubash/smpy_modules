import { build } from 'vite';
import { expect, it } from 'vitest';

it('builds standalone analytics entries without resolving optional @simple-module-py/ai', async () => {
  const result = await build({
    configFile: false,
    logLevel: 'silent',
    build: {
      write: false,
      rolldownOptions: {
        preserveEntrySignatures: 'strict',
        input: [
          'modules/analytics/sm_analytics/index.ts',
          'modules/analytics/sm_analytics/pages/Dashboard.tsx',
        ],
        external(id) {
          if (id.startsWith('@simple-module-py/ai')) {
            throw new Error('Standalone analytics must not resolve @simple-module-py/ai');
          }
          return !id.startsWith('.') && !id.startsWith('/');
        },
      },
    },
  });
  if (!('output' in result)) throw new Error('Expected an in-memory bundle');
  expect(result.output.filter((output) => output.type === 'chunk' && output.isEntry)).toHaveLength(
    2,
  );
});
