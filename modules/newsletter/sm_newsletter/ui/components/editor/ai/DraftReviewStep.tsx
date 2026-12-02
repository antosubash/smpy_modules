/** Step 2 of "Draft from articles": review, edit, and insert the AI draft. */

import { AiQuotaError } from '@simple-module-py/ai';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { DialogFooter } from '@simple-module-py/ui/components/ui/dialog';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { Label } from '@simple-module-py/ui/components/ui/label';
import { Textarea } from '@simple-module-py/ui/components/ui/textarea';
import { Loader2, RefreshCw } from 'lucide-react';
import { useId } from 'react';

import { keys, useT } from '../../../utils/i18n';
import type { Block } from '../../../utils/types';

const copy = keys.newsletter.editor.ai;

interface DraftReviewStepProps {
  subject: string;
  onSubjectChange: (value: string) => void;
  preheader: string;
  onPreheaderChange: (value: string) => void;
  intro: string;
  onIntroChange: (value: string) => void;
  applyMeta: boolean;
  onApplyMetaChange: (value: boolean) => void;
  hasExistingBody: boolean;
  mode: 'append' | 'replace';
  onModeChange: (mode: 'append' | 'replace') => void;
  blocks: Block[];
  loading: boolean;
  error: unknown;
  onBack: () => void;
  onRegenerate: () => void;
  onDiscard: () => void;
  onAccept: () => void;
}

export function DraftReviewStep({
  subject,
  onSubjectChange,
  preheader,
  onPreheaderChange,
  intro,
  onIntroChange,
  applyMeta,
  onApplyMetaChange,
  hasExistingBody,
  mode,
  onModeChange,
  blocks,
  loading,
  error,
  onBack,
  onRegenerate,
  onDiscard,
  onAccept,
}: DraftReviewStepProps) {
  const { t } = useT();
  const subjectId = useId();
  const preheaderId = useId();
  const introId = useId();
  const metaCheckboxId = useId();
  const cards = blocks.filter((b) => b.type === 'ArticleCard');

  return (
    <div className="space-y-4">
      {error !== null && error !== undefined && <AiQuotaError error={error} />}

      <div className="space-y-1.5">
        <Label htmlFor={introId}>{t(copy.draft_intro_label)}</Label>
        <Textarea
          id={introId}
          rows={4}
          value={intro}
          disabled={loading}
          onChange={(e) => onIntroChange(e.target.value)}
        />
      </div>

      <div className="space-y-1.5">
        <p className="text-sm font-medium">{t(copy.draft_cards_label, { count: cards.length })}</p>
        <ul className="max-h-36 space-y-1 overflow-y-auto rounded border bg-muted/30 p-2 text-xs">
          {cards.map((card) => (
            <li key={card.props.id} className="truncate font-medium">
              {String(card.props.title ?? '')}
            </li>
          ))}
        </ul>
      </div>

      <div className="space-y-2 rounded border p-3">
        <label htmlFor={metaCheckboxId} className="flex items-center gap-2 text-sm">
          <input
            id={metaCheckboxId}
            type="checkbox"
            checked={applyMeta}
            disabled={loading}
            onChange={(e) => onApplyMetaChange(e.target.checked)}
          />
          <span>{t(copy.draft_apply_meta)}</span>
        </label>
        {applyMeta && (
          <div className="grid gap-2 pt-1 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor={subjectId}>{t(copy.draft_subject_label)}</Label>
              <Input
                id={subjectId}
                value={subject}
                maxLength={300}
                disabled={loading}
                onChange={(e) => onSubjectChange(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor={preheaderId}>{t(copy.draft_preheader_label)}</Label>
              <Input
                id={preheaderId}
                value={preheader}
                maxLength={300}
                disabled={loading}
                onChange={(e) => onPreheaderChange(e.target.value)}
              />
            </div>
          </div>
        )}
      </div>

      {hasExistingBody && (
        <fieldset className="space-y-1.5">
          <legend className="text-sm font-medium">{t(copy.draft_mode_label)}</legend>
          <div className="flex flex-wrap gap-3 text-sm">
            {(['append', 'replace'] as const).map((option) => (
              <label key={option} className="flex items-center gap-1.5">
                <input
                  type="radio"
                  name="draft-insert-mode"
                  value={option}
                  checked={mode === option}
                  disabled={loading}
                  onChange={() => onModeChange(option)}
                />
                <span>
                  {t(option === 'append' ? copy.draft_mode_append : copy.draft_mode_replace)}
                </span>
              </label>
            ))}
          </div>
        </fieldset>
      )}

      <DialogFooter className="gap-2 sm:justify-between">
        <div className="flex items-center gap-2">
          <Button type="button" variant="ghost" size="sm" disabled={loading} onClick={onBack}>
            {t(copy.draft_back)}
          </Button>
          <Button type="button" variant="ghost" size="sm" disabled={loading} onClick={onRegenerate}>
            {loading ? (
              <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            ) : (
              <RefreshCw className="size-4" aria-hidden="true" />
            )}
            <span>{t(copy.draft_regenerate)}</span>
          </Button>
        </div>
        <div className="flex items-center gap-2">
          <Button type="button" variant="outline" onClick={onDiscard}>
            {t(copy.draft_discard)}
          </Button>
          <Button type="button" disabled={loading || blocks.length === 0} onClick={onAccept}>
            {t(copy.draft_accept)}
          </Button>
        </div>
      </DialogFooter>
    </div>
  );
}
