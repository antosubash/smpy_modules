import { Label } from '@simple-module-py/ui/components/ui/label';
import { NativeSelect } from '@simple-module-py/ui/components/ui/native-select';
import { RadioGroup, RadioGroupItem } from '@simple-module-py/ui/components/ui/radio-group';
import { useEffect, useId, useState } from 'react';

import type { MetaPatch } from '../../hooks/usePendingEdits';
import { errorMessage } from '../../utils/http';
import { keys, useT } from '../../utils/i18n';
import { keilaApi } from '../../utils/keilaApi';
import type { KeilaSegment } from '../../utils/keilaTypes';
import type { CampaignDetail } from '../../utils/types';

const copy = keys.newsletter.audience;
const KEILA_SEGMENT_PREFIX = 'keila_segment:';

type KeilaChoice = { kind: 'all' } | { kind: 'keila_segment'; segmentId: string };
type KeilaKind = KeilaChoice['kind'];

function parseKeilaAudience(raw: string): KeilaChoice {
  if (raw.startsWith(KEILA_SEGMENT_PREFIX) && raw.length > KEILA_SEGMENT_PREFIX.length) {
    return { kind: 'keila_segment', segmentId: raw.slice(KEILA_SEGMENT_PREFIX.length) };
  }
  return { kind: 'all' };
}

function formatKeilaAudience(choice: KeilaChoice): string {
  return choice.kind === 'keila_segment' ? `${KEILA_SEGMENT_PREFIX}${choice.segmentId}` : 'all';
}

interface Props {
  campaign: CampaignDetail;
  readOnly: boolean;
  onChange: (patch: MetaPatch) => void;
  onUnfinished?: (unfinished: boolean) => void;
}

/** Audience picker for Keila campaigns: all active Keila contacts or one Keila segment. */
export function KeilaAudiencePicker({ campaign, readOnly, onChange, onUnfinished }: Props) {
  const { t } = useT();
  const id = useId();
  const [segments, setSegments] = useState<KeilaSegment[] | null>(null);
  const [segmentsError, setSegmentsError] = useState<string | null>(null);
  const [choice, setChoice] = useState<KeilaChoice>(() => parseKeilaAudience(campaign.audience));
  const [pending, setPending] = useState<KeilaKind | null>(null);

  useEffect(() => {
    const abort = new AbortController();
    setSegmentsError(null);
    setSegments(null);
    keilaApi
      .listKeilaSegments(abort.signal)
      .then((res) => !abort.signal.aborted && setSegments(res.items))
      .catch((e) => !abort.signal.aborted && setSegmentsError(errorMessage(e, t)));
    return () => abort.abort();
  }, [t]);

  const kind: KeilaKind = pending ?? choice.kind;
  const complete = pending === null;

  useEffect(() => {
    onUnfinished?.(!complete);
  }, [complete, onUnfinished]);
  useEffect(() => () => onUnfinished?.(false), [onUnfinished]);

  const apply = (next: KeilaChoice) => {
    setChoice(next);
    setPending(null);
    onChange({ audience: formatKeilaAudience(next) });
  };

  const pick = (next: KeilaKind) => {
    if (next === 'all') return apply({ kind: 'all' });
    if (next === choice.kind) return setPending(null);
    setPending(next);
  };

  const missing =
    choice.kind === 'keila_segment' &&
    segments !== null &&
    !segments.some((s) => s.id === choice.segmentId);

  return (
    <section aria-label={t(copy.title)} className="space-y-2 border-b px-4 py-3">
      <p className="text-sm font-medium">{t(copy.title)}</p>
      <RadioGroup
        value={kind}
        onValueChange={(v) => pick(v as KeilaKind)}
        disabled={readOnly}
        className="flex flex-wrap gap-4"
      >
        <div className="flex items-center gap-2">
          <RadioGroupItem id={`${id}-all`} value="all" />
          <Label htmlFor={`${id}-all`}>{t(copy.keila_all)}</Label>
        </div>
        <div className="flex items-center gap-2">
          <RadioGroupItem id={`${id}-keila_segment`} value="keila_segment" />
          <Label htmlFor={`${id}-keila_segment`}>{t(copy.keila_segment)}</Label>
        </div>
      </RadioGroup>

      {kind === 'keila_segment' && (
        <div className="flex items-center gap-2">
          <Label htmlFor={`${id}-segment-value`}>{t(copy.keila_segment_label)}</Label>
          {segmentsError !== null ? (
            <p role="alert" className="text-sm text-destructive">
              {segmentsError}
            </p>
          ) : segments !== null && segments.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t(copy.keila_no_segments)}</p>
          ) : (
            <NativeSelect
              id={`${id}-segment-value`}
              disabled={readOnly}
              value={
                choice.kind === 'keila_segment' && !pending && !missing ? choice.segmentId : ''
              }
              onChange={(e) =>
                e.target.value && apply({ kind: 'keila_segment', segmentId: e.target.value })
              }
            >
              <option value="" disabled>
                —
              </option>
              {(segments ?? []).map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </NativeSelect>
          )}
        </div>
      )}

      {missing && (
        <p role="alert" className="text-sm text-destructive">
          {t(copy.keila_segment_missing)}
        </p>
      )}
    </section>
  );
}
