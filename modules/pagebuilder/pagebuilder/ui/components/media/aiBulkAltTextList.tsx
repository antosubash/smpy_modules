/** Reviewable list of bulk alt-text suggestions with per-item edit & selection. */

import { parseAiError } from '@simple-module-py/ai';
import { Input } from '@simple-module-py/ui/components/ui/input';

import type { BulkAltTextItem } from '../../utils/mediaApi';
import { HttpError } from '../../utils/request';

export function toAiErrorInput(err: unknown): unknown {
  if (err instanceof HttpError) {
    return {
      status: err.status,
      body: err.data ?? { detail: err.message, code: err.code },
    };
  }
  return err;
}

export interface EditableAltTextItem extends BulkAltTextItem {
  draft: string;
  selected: boolean;
}

export function toEditableItems(items: BulkAltTextItem[]): EditableAltTextItem[] {
  return items.map((item) => {
    const text = item.suggested_alt_text ?? '';
    return {
      ...item,
      draft: text,
      selected: !item.error && text.trim().length > 0,
    };
  });
}

interface Props {
  items: EditableAltTextItem[];
  disabled: boolean;
  onToggle: (assetId: number, selected: boolean) => void;
  onChangeDraft: (assetId: number, draft: string) => void;
}

export function BulkAltTextReviewList({ items, disabled, onToggle, onChangeDraft }: Props) {
  return (
    <ul className="max-h-96 space-y-3 overflow-y-auto pr-1">
      {items.map((item) => (
        <li
          key={item.asset_id}
          className="flex items-start gap-3 rounded-md border p-2.5"
          data-testid={`bulk-alt-row-${item.asset_id}`}
        >
          <input
            type="checkbox"
            checked={item.selected}
            disabled={disabled || Boolean(item.error)}
            onChange={(e) => onToggle(item.asset_id, e.target.checked)}
            aria-label={item.original_filename}
            className="mt-2 size-4"
          />
          <img
            src={item.url}
            alt={item.original_filename}
            className="size-12 shrink-0 rounded border bg-muted object-cover"
          />
          <div className="min-w-0 flex-1 space-y-1">
            <div className="truncate text-xs font-medium">{item.original_filename}</div>
            {item.error ? (
              <p className="text-xs text-destructive">{parseAiError(item.error).message}</p>
            ) : (
              <Input
                value={item.draft}
                disabled={disabled}
                onChange={(e) => onChangeDraft(item.asset_id, e.target.value)}
                aria-label={item.original_filename}
              />
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}
