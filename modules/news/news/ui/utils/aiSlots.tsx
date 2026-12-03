/**
 * Zero-AI-import slot registry for optional `@simple-module-py/ai` controls (#393).
 *
 * News pages and editor components import only from this file, so a standalone
 * bundle built without `@simple-module-py/ai` never resolves that package.
 * When `simple_module_ai` IS installed, its `puck-blocks.ts` globs
 * `news/ai-extensions.ts`, which registers the real control here.
 */

import type React from 'react';

export interface ArticleTranslateDraftSlotProps {
  articleId: number;
  targetLocale: string;
  sourceArticleId?: number | null;
  expectedUpdatedAt?: string | null;
  disabled?: boolean;
  /** True when the editor currently has unsaved local edits. */
  dirty?: boolean;
  /** Called once the background translation job completes so the editor reloads the draft. */
  onTranslated: () => void;
  /** Optional poll interval override (ms), used by tests. */
  pollIntervalMs?: number;
}

type ArticleTranslateDraftRenderer = React.ComponentType<ArticleTranslateDraftSlotProps>;

let translateDraftControl: ArticleTranslateDraftRenderer | null = null;

/** Register the optional AI article draft-translation control. */
export function registerArticleTranslateDraftControl(
  component: ArticleTranslateDraftRenderer,
): void {
  translateDraftControl = component;
}

/** Clear registered AI slots (test helper). */
export function resetNewsAiSlots(): void {
  translateDraftControl = null;
}

/** Renders the registered AI draft-translation control, or `null` when absent. */
export function ArticleTranslateDraftSlot(props: ArticleTranslateDraftSlotProps) {
  const Component = translateDraftControl;
  if (!Component) return null;
  return <Component {...props} />;
}
