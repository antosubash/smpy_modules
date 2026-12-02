/**
 * "Draft from articles" trigger button and two-step dialog (#394).
 *
 * Uses `@simple-module-py/ai`'s `AiAssistButton` and `useAiStatus`.
 * Nothing is saved until the user clicks "Insert draft", which applies the
 * blocks into the editor state (saved through the normal `expected_revision`
 * PATCH flow).
 */

import { AiAssistButton, useAiStatus } from '@simple-module-py/ai';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@simple-module-py/ui/components/ui/dialog';
import { useCallback, useEffect, useRef, useState } from 'react';

import { api } from '../../../utils/api';
import { keys, useT } from '../../../utils/i18n';
import type { ArticleCardHit, ArticleDraft } from '../../../utils/types';
import type { DraftFromArticlesSlotProps } from '../aiRegistry';
import { sanitizeHeaderInput } from '../CampaignMeta';
import { ArticleSelectStep, MAX_DRAFT_ARTICLES } from './ArticleSelectStep';
import { DraftReviewStep } from './DraftReviewStep';
import { applyEditedIntro, mergeDraftBlocks } from './draftBlocks';

const copy = keys.newsletter.editor.ai;

export function DraftFromArticlesAssist({
  newsAvailable,
  disabled,
  existingBlocks,
  onApply,
}: DraftFromArticlesSlotProps) {
  const { t } = useT();
  const status = useAiStatus();
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<ArticleCardHit[]>([]);
  const [tone, setTone] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [draft, setDraft] = useState<ArticleDraft | null>(null);
  const [subject, setSubject] = useState('');
  const [preheader, setPreheader] = useState('');
  const [intro, setIntro] = useState('');
  const [applyMeta, setApplyMeta] = useState(true);
  const [mode, setMode] = useState<'append' | 'replace'>('append');
  const abortRef = useRef<AbortController | null>(null);

  const cancelInFlight = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  useEffect(() => cancelInFlight, [cancelInFlight]);

  const reset = useCallback(() => {
    cancelInFlight();
    setSelected([]);
    setTone('');
    setLoading(false);
    setError(null);
    setDraft(null);
    setSubject('');
    setPreheader('');
    setIntro('');
    setApplyMeta(true);
    setMode(existingBlocks.length > 0 ? 'append' : 'replace');
  }, [cancelInFlight, existingBlocks.length]);

  const handleOpenChange = (next: boolean) => {
    if (!next) cancelInFlight();
    else reset();
    setOpen(next);
  };

  const toggleArticle = (hit: ArticleCardHit) => {
    setSelected((prev) => {
      if (prev.some((a) => a.source_id === hit.source_id)) {
        return prev.filter((a) => a.source_id !== hit.source_id);
      }
      if (prev.length >= MAX_DRAFT_ARTICLES) return prev;
      return [...prev, hit];
    });
  };

  const removeArticle = (sourceId: number) => {
    setSelected((prev) => prev.filter((a) => a.source_id !== sourceId));
  };

  const generate = useCallback(async () => {
    if (selected.length === 0) return;
    cancelInFlight();
    const controller = new AbortController();
    abortRef.current = controller;
    setLoading(true);
    setError(null);
    try {
      const result = await api.draftFromArticles(
        {
          article_ids: selected.map((a) => a.source_id),
          tone: tone.trim() || undefined,
        },
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setDraft(result);
      setSubject(result.subject);
      setPreheader(result.preheader);
      setIntro(result.intro);
    } catch (err) {
      if (controller.signal.aborted) return;
      setError(err);
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [cancelInFlight, selected, tone]);

  if (!newsAvailable || !status.fast) return null;

  const handleAccept = () => {
    if (!draft) return;
    const updatedBlocks = applyEditedIntro(draft.blocks, intro);
    const merged = mergeDraftBlocks(existingBlocks, updatedBlocks, mode);
    const cleanSubject = sanitizeHeaderInput(subject, 300);
    const cleanPreheader = sanitizeHeaderInput(preheader, 300);
    onApply({
      blocks: merged,
      subject: applyMeta && cleanSubject ? cleanSubject : undefined,
      preheader: applyMeta && cleanPreheader ? cleanPreheader : undefined,
    });
    setOpen(false);
  };

  return (
    <>
      <AiAssistButton
        tier="fast"
        size="sm"
        variant="outline"
        label={t(copy.draft_trigger)}
        disabled={disabled}
        onClick={() => handleOpenChange(true)}
        data-testid="ai-draft-from-articles"
      />
      <Dialog open={open} onOpenChange={handleOpenChange}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>{t(copy.draft_title)}</DialogTitle>
            <DialogDescription>
              {t(draft ? copy.draft_review_description : copy.draft_description)}
            </DialogDescription>
          </DialogHeader>

          {draft ? (
            <DraftReviewStep
              subject={subject}
              onSubjectChange={setSubject}
              preheader={preheader}
              onPreheaderChange={setPreheader}
              intro={intro}
              onIntroChange={setIntro}
              applyMeta={applyMeta}
              onApplyMetaChange={setApplyMeta}
              hasExistingBody={existingBlocks.length > 0}
              mode={mode}
              onModeChange={setMode}
              blocks={draft.blocks}
              loading={loading}
              error={error}
              onBack={() => {
                setDraft(null);
                setError(null);
              }}
              onRegenerate={() => void generate()}
              onDiscard={() => handleOpenChange(false)}
              onAccept={handleAccept}
            />
          ) : (
            <ArticleSelectStep
              open={open}
              selected={selected}
              onToggle={toggleArticle}
              onRemove={removeArticle}
              tone={tone}
              onToneChange={setTone}
              loading={loading}
              error={error}
              onCancel={() => handleOpenChange(false)}
              onGenerate={() => void generate()}
            />
          )}
        </DialogContent>
      </Dialog>
    </>
  );
}
