/**
 * Registers the `SiteSearch` block in pagebuilder's palette when pagebuilder is installed.
 *
 * Named `pagebuilder-blocks.ts` so pagebuilder's own `puck-blocks.ts` globs it in only when
 * pagebuilder is present (`@simple-module-py/pagebuilder` is an optional peer dependency).
 */

import { registerPuckBlocks } from '@simple-module-py/pagebuilder';

import { SiteSearchBlock } from './ui/blocks/SiteSearchBlock';
import { keys } from './ui/utils/i18n';

try {
  registerPuckBlocks({
    blocks: { SiteSearch: SiteSearchBlock },
    // Catalogue key resolved by pagebuilder's localizeConfig at render.
    category: { key: 'search', title: keys.search.block.palette_group },
    // Allowed in site header/footer layouts as well as page content.
    layout: true,
  });
} catch (error) {
  console.warn('[search] SiteSearch block not registered:', error);
}
