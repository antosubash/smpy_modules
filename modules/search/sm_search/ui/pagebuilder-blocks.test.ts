import { readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { registeredBlocks } from '@simple-module-py/pagebuilder';
import { describe, expect, it } from 'vitest';

import '../pagebuilder-blocks';
import { keys } from './utils/i18n';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '..'); // sm_search
const PAGEBUILDER = /['"]@simple-module-py\/pagebuilder['"]/;

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      if (name !== 'node_modules' && name !== 'static') walk(path, out);
    } else if (/\.(ts|tsx)$/.test(name)) {
      out.push(path);
    }
  }
  return out;
}

describe('search pagebuilder-blocks registration', () => {
  it('registers SiteSearch in the search category with layout: true and i18n keys', () => {
    const entry = registeredBlocks().find((reg) => 'SiteSearch' in reg.blocks);
    expect(entry).toBeDefined();
    expect(entry?.category).toEqual({
      key: 'search',
      title: keys.search.block.palette_group,
    });
    expect(entry?.layout).toBe(true);

    const block = entry?.blocks.SiteSearch;
    expect(block?.label).toBe(keys.search.block.label);
    expect(block?.defaultProps).toEqual({
      mode: 'redirect',
      placeholder: '',
      maxResults: 5,
      showSourceFilter: false,
    });
  });

  it('keeps @simple-module-py/pagebuilder imports confined to pagebuilder-blocks.ts and ui/blocks/', () => {
    const offenders = walk(ROOT)
      .filter((file) => PAGEBUILDER.test(readFileSync(file, 'utf8')))
      .map((file) => relative(ROOT, file))
      .filter(
        (file) =>
          file !== 'pagebuilder-blocks.ts' &&
          !file.startsWith('ui/blocks/') &&
          !/\.test\.tsx?$/.test(file),
      );
    expect(offenders).toEqual([]);
  });
});
