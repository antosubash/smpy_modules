/**
 * Registers PageBuilder's optional AI UI extensions when `@simple-module-py/ai`
 * is installed. Discovered by `sm_ai/puck-blocks.ts` via `import.meta.glob`.
 */

import { TranslateDraftControl } from './ui/components/editor/TranslateDraftControl';
import { registerTranslateDraftControl } from './ui/utils/aiSlots';

registerTranslateDraftControl(TranslateDraftControl);
