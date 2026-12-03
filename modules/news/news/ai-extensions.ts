/**
 * Registers News' optional AI UI extensions when `@simple-module-py/ai` is
 * installed. Discovered by `sm_ai/puck-blocks.ts` via `import.meta.glob`.
 */

import { TranslateArticleDraftControl } from './ui/components/editor/TranslateArticleDraftControl';
import { registerArticleTranslateDraftControl } from './ui/utils/aiSlots';

registerArticleTranslateDraftControl(TranslateArticleDraftControl);
