/**
 * Optional AI UI slot registry for the newsletter campaign editor (#394).
 *
 * This module has ZERO imports from `@simple-module-py/ai`. When `simple_module_ai`
 * is installed, `sm_ai/puck-blocks.ts` eagerly loads `sm_newsletter/ai-extensions.ts`,
 * which registers the concrete AI controls here. Without `simple_module_ai`, every
 * slot renders `null` and the newsletter bundle builds standalone.
 */

import { type ComponentType, createElement } from 'react';

import type { Block } from '../../utils/types';

export type SuggestFieldName = 'subject' | 'preheader';

export interface SuggestFieldSlotProps {
  field: SuggestFieldName;
  body: Block[];
  subject: string;
  preheader: string;
  disabled: boolean;
  onApply: (value: string) => void;
}

export interface AppliedArticleDraft {
  blocks: Block[];
  subject?: string;
  preheader?: string;
}

export interface DraftFromArticlesSlotProps {
  newsAvailable: boolean;
  disabled: boolean;
  existingBlocks: Block[];
  onApply: (draft: AppliedArticleDraft) => void;
}

let SuggestFieldComponent: ComponentType<SuggestFieldSlotProps> | undefined;
let DraftFromArticlesComponent: ComponentType<DraftFromArticlesSlotProps> | undefined;

/** Registered at boot only by the optional `ai-extensions.ts` entry. */
export function registerSuggestField(
  component: ComponentType<SuggestFieldSlotProps> | undefined,
): void {
  SuggestFieldComponent = component;
}

/** Registered at boot only by the optional `ai-extensions.ts` entry. */
export function registerDraftFromArticles(
  component: ComponentType<DraftFromArticlesSlotProps> | undefined,
): void {
  DraftFromArticlesComponent = component;
}

export function SuggestFieldSlot(props: SuggestFieldSlotProps) {
  if (!SuggestFieldComponent) return null;
  return createElement(SuggestFieldComponent, props);
}

export function DraftFromArticlesSlot(props: DraftFromArticlesSlotProps) {
  if (!DraftFromArticlesComponent) return null;
  return createElement(DraftFromArticlesComponent, props);
}
