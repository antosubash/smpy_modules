/**
 * Zero-AI-import slot registry for optional `@simple-module-py/ai` controls (#393).
 *
 * Pagebuilder's pages and editor components import only from this file, so a
 * standalone bundle built without `@simple-module-py/ai` never resolves that
 * package. When `simple_module_ai` IS installed, its `puck-blocks.ts` globs
 * `pagebuilder/ai-extensions.ts`, which registers the real control here.
 */

import type React from 'react';

export interface PageTranslateDraftSlotProps {
  pageId: number;
  targetLocale: string;
  sourcePageId?: number | null;
  expectedUpdatedAt?: string | null;
  disabled?: boolean;
  /** True when the editor currently has unsaved local edits. */
  dirty?: boolean;
  /** Called once the background translation job completes so the editor reloads the draft. */
  onTranslated: () => void;
  /** Optional poll interval override (ms), used by tests. */
  pollIntervalMs?: number;
}

type TranslateDraftRenderer = React.ComponentType<PageTranslateDraftSlotProps>;

let translateDraftControl: TranslateDraftRenderer | null = null;

/** Register the optional AI draft-translation control. */
export function registerTranslateDraftControl(component: TranslateDraftRenderer): void {
  translateDraftControl = component;
}

/** Clear registered AI slots (test helper). */
export function resetAiSlots(): void {
  translateDraftControl = null;
}

/** Renders the registered AI draft-translation control, or `null` when absent. */
export function TranslateDraftSlot(props: PageTranslateDraftSlotProps) {
  const Component = translateDraftControl;
  if (!Component) return null;
  return <Component {...props} />;
}
