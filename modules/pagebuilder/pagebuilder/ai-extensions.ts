/**
 * Registers pagebuilder's AI-assisted SEO controls when `simple_module_ai` is installed.
 *
 * Deliberately NOT named `puck-blocks.ts`: the host globs every module's `puck-blocks.ts`
 * eagerly, whereas `sm_ai/puck-blocks.ts` globs `ai-extensions.ts`. A host without
 * `simple_module_ai` never builds this file, so `@simple-module-py/ai` stays truly optional.
 */

import { SeoAiAssist } from './ui/components/editor/SeoAiAssist';
import { registerSeoAiAssist } from './ui/components/editor/seoAiSlot';

registerSeoAiAssist(SeoAiAssist);
