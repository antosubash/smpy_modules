/**
 * Optional AI assist slot for news SEO headline, meta description, and excerpt fields (#392).
 *
 * Zero imports from `@simple-module-py/ai`: when `simple_module_ai` is not
 * installed, nothing registers here and `<NewsSeoAiAssistSlot>` renders `null`.
 * When it IS installed, `sm_ai/puck-blocks.ts` globs `news/ai-extensions.ts`,
 * which registers the real AI-backed control.
 */

import type { ComponentType } from 'react';

import type { NewsSeoSuggestField } from '../../utils/api';

export type NewsSeoAiField = NewsSeoSuggestField;

export interface NewsSeoAiAssistProps {
  articleId: number;
  field: NewsSeoAiField;
  title?: string;
  label?: string;
  disabled?: boolean;
  onApply: (value: string) => void;
}

let registeredComponent: ComponentType<NewsSeoAiAssistProps> | null = null;

export function registerNewsSeoAiAssist(
  component: ComponentType<NewsSeoAiAssistProps> | null,
): void {
  registeredComponent = component;
}

export function NewsSeoAiAssistSlot(props: NewsSeoAiAssistProps) {
  const Component = registeredComponent;
  if (!Component) return null;
  return <Component {...props} />;
}
