/**
 * Registers News' optional AI UI extensions when `@simple-module-py/ai` is
 * installed. Discovered by `sm_ai/puck-blocks.ts` via `import.meta.glob`.
 *
 * Deliberately NOT named `puck-blocks.ts`: a host without `simple_module_ai`
 * never builds this file, so `@simple-module-py/ai` stays truly optional.
 */

import { NewsSeoAiAssist } from './ui/components/editor/NewsSeoAiAssist';
import { registerNewsSeoAiAssist } from './ui/components/editor/seoAiSlot';
import { TranslateArticleDraftControl } from './ui/components/editor/TranslateArticleDraftControl';
import { registerArticleTranslateDraftControl } from './ui/utils/aiSlots';

registerNewsSeoAiAssist(NewsSeoAiAssist);
registerArticleTranslateDraftControl(TranslateArticleDraftControl);
