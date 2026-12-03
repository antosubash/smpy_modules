/**
 * Optional AI extensions contributed by `@simple-module-py/pagebuilder`.
 *
 * Loaded ONLY by `modules/ai/sm_ai/puck-blocks.ts` via its eager glob over
 * sibling `ai-extensions.ts` files. A host without `@simple-module-py/ai`
 * never imports or bundles this file.
 */

import { SeoAiAssist } from './ui/components/editor/SeoAiAssist';
import { registerSeoAiAssist } from './ui/components/editor/seoAiSlot';
import { TranslateDraftControl } from './ui/components/editor/TranslateDraftControl';
import { SingleAltTextSuggest } from './ui/components/media/aiAltTextControls';
import { registerMediaAltTextControls } from './ui/components/media/aiAltTextRegistry';
import { BulkAltTextSuggest } from './ui/components/media/aiBulkAltTextDialog';
import { registerTranslateDraftControl } from './ui/utils/aiSlots';

registerSeoAiAssist(SeoAiAssist);
registerMediaAltTextControls({
  Single: SingleAltTextSuggest,
  Bulk: BulkAltTextSuggest,
});
registerTranslateDraftControl(TranslateDraftControl);
