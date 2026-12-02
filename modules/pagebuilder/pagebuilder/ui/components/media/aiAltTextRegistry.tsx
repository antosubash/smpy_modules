/**
 * Optional AI alt-text control slots for the media library and asset detail
 * screens.
 *
 * This module carries ZERO imports of `@simple-module-py/ai`. When the AI
 * module is installed, `sm_ai/puck-blocks.ts` eagerly globs
 * `pagebuilder/ai-extensions.ts`, which populates these slots at app start.
 * Without the AI module, both slots render `null`.
 */

import type { ComponentType } from 'react';

export interface SingleAltTextSuggestProps {
  assetId: number;
  contentType: string;
  locales: string[];
  defaultLocale: string;
  disabled?: boolean;
  onApply: (altText: string) => void;
}

export interface BulkAltTextSuggestProps {
  locales: string[];
  defaultLocale: string;
  folder: string | null;
  onApplied: () => void;
}

interface MediaAltTextControls {
  Single: ComponentType<SingleAltTextSuggestProps> | null;
  Bulk: ComponentType<BulkAltTextSuggestProps> | null;
}

const registry: MediaAltTextControls = {
  Single: null,
  Bulk: null,
};

export function registerMediaAltTextControls(controls: {
  Single: ComponentType<SingleAltTextSuggestProps>;
  Bulk: ComponentType<BulkAltTextSuggestProps>;
}): void {
  registry.Single = controls.Single;
  registry.Bulk = controls.Bulk;
}

export function resetMediaAltTextControls(): void {
  registry.Single = null;
  registry.Bulk = null;
}

export function MediaAltTextSuggestSlot(props: SingleAltTextSuggestProps) {
  const Component = registry.Single;
  return Component ? <Component {...props} /> : null;
}

export function MediaBulkAltTextSlot(props: BulkAltTextSuggestProps) {
  const Component = registry.Bulk;
  return Component ? <Component {...props} /> : null;
}
