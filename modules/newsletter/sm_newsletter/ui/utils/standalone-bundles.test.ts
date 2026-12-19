import { build } from 'vite';
import { expect, it } from 'vitest';

it('builds standalone newsletter entries without resolving optional @simple-module-py/ai', async () => {
  const result = await build({
    configFile: false,
    logLevel: 'silent',
    build: {
      write: false,
      rolldownOptions: {
        preserveEntrySignatures: 'strict',
        input: [
          'modules/newsletter/sm_newsletter/index.ts',
          'modules/newsletter/sm_newsletter/pages/CampaignEditor.tsx',
          'modules/newsletter/sm_newsletter/pages/Campaigns.tsx',
        ],
        external(id) {
          if (id.startsWith('@simple-module-py/ai')) {
            throw new Error('Standalone newsletter must not resolve @simple-module-py/ai');
          }
          return !id.startsWith('.') && !id.startsWith('/');
        },
      },
    },
  });
  if (!('output' in result)) throw new Error('Expected an in-memory bundle');
  expect(result.output.filter((output) => output.type === 'chunk' && output.isEntry)).toHaveLength(
    3,
  );
});
