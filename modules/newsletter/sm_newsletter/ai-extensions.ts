/**
 * Registers newsletter's optional AI controls when `@simple-module-py/ai` is
 * installed (#394).
 *
 * This file is NEVER imported by newsletter's own pages or `index.ts`.
 * `sm_ai/puck-blocks.ts` globs every sibling package's `ai-extensions.ts`
 * eagerly, so this module only enters the bundle on hosts that install
 * `simple_module_ai`.
 */

import {
  registerDraftFromArticles,
  registerSuggestField,
} from './ui/components/editor/aiRegistry';
import { DraftFromArticlesAssist } from './ui/components/editor/ai/DraftFromArticlesDialog';
import { SuggestFieldAssist } from './ui/components/editor/ai/SuggestFieldAssist';

registerSuggestField(SuggestFieldAssist);
registerDraftFromArticles(DraftFromArticlesAssist);
