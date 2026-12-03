/**
 * Optional AI assist slot for pagebuilder SEO fields (#392).
 *
 * Zero imports from `@simple-module-py/ai`: when `simple_module_ai` is not
 * installed, nothing registers here and `<SeoAiAssistSlot>` renders `null`.
 * When it IS installed, `sm_ai/puck-blocks.ts` globs `pagebuilder/ai-extensions.ts`,
 * which registers the real AI-backed control.
 */

import type { ComponentType } from 'react';

import type { SeoSuggestField } from '../../utils/pagesApi';

export type SeoAiField = SeoSuggestField;

export interface SeoAiAssistProps {
  field: SeoAiField;
  pageId: number | null;
  title: string;
  locale: string;
  draftData: Record<string, unknown>;
  disabled?: boolean;
  onApply: (value: string) => void;
}

let registeredComponent: ComponentType<SeoAiAssistProps> | null = null;

export function registerSeoAiAssist(component: ComponentType<SeoAiAssistProps> | null): void {
  registeredComponent = component;
}

export function SeoAiAssistSlot(props: SeoAiAssistProps) {
  const Component = registeredComponent;
  if (!Component) return null;
  return <Component {...props} />;
}
