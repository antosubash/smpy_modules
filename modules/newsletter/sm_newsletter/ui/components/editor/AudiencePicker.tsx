/**
 * Who a campaign goes to: the whole list, one tag, or a saved segment, with a
 * live "about N subscribers" under it. A choice is saved through the editor's
 * `saveMeta` (`onChange({ audience })`), so it shares the debounce, the
 * revision and the flush of every other edit. A tag or segment not picked yet
 * saves nothing and asks for no count, and is reported through `onUnfinished`:
 * the saved audience is still the old one, so the editor blocks sending until
 * a value is picked or the choice is reverted.
 *
 * A tag or segment count needs `records.view` (`canCount`); without it, and on a
 * read-only campaign, no count is asked for.
 */

import { Label } from '@simple-module-py/ui/components/ui/label';
import { NativeSelect } from '@simple-module-py/ui/components/ui/native-select';
import { RadioGroup, RadioGroupItem } from '@simple-module-py/ui/components/ui/radio-group';
import { useEffect, useId, useState } from 'react';

import { useAudienceCount } from '../../hooks/useAudienceCount';
import { useListFields } from '../../hooks/useListFields';
import type { MetaPatch } from '../../hooks/usePendingEdits';
import { api, errorMessage } from '../../utils/api';
import { type AudienceChoice, formatAudience, parseAudience } from '../../utils/audience';
import { keys, useT } from '../../utils/i18n';
import type { CampaignDetail, Segment } from '../../utils/types';
import { KeilaAudiencePicker } from './KeilaAudiencePicker';

const copy = keys.newsletter.audience;

type Kind = AudienceChoice['kind'];

interface Props {
  campaign: CampaignDetail;
  readOnly: boolean;
  /** The page's `can_count` (`records.view`). */
  canCount?: boolean;
  onChange: (patch: MetaPatch) => void;
  /** True while a tag or segment kind is chosen without its value. */
  onUnfinished?: (unfinished: boolean) => void;
}

export function AudiencePicker(props: Props) {
  if (props.campaign.list_type_key === 'keila') {
    return (
      <KeilaAudiencePicker
        campaign={props.campaign}
        readOnly={props.readOnly}
        onChange={props.onChange}
        onUnfinished={props.onUnfinished}
      />
    );
  }
  return <RecordsAudiencePicker {...props} />;
}

function RecordsAudiencePicker({
  campaign,
  readOnly,
  canCount = true,
  onChange,
  onUnfinished,
}: Props) {
  const { t } = useT();
  const id = useId();
  const listKey = campaign.list_type_key;
  const { fields } = useListFields(listKey);
  const [segments, setSegments] = useState<Segment[] | null>(null);
  const [segmentsError, setSegmentsError] = useState<string | null>(null);
  const [choice, setChoice] = useState<AudienceChoice>(() => parseAudience(campaign.audience));
  const [pending, setPending] = useState<Kind | null>(null);

  useEffect(() => {
    let live = true;
    setSegmentsError(null);
    setSegments(null); // another list's segments must not judge this list's choice
    api
      .listSegments(listKey)
      .then((s) => live && setSegments(s))
      .catch((e) => live && setSegmentsError(errorMessage(e, t)));
    return () => {
      live = false;
    };
  }, [listKey, t]);

  const tagChoices = fields?.find((f) => f.key === 'tags')?.choices ?? [];
  const hasTags = fields === null || fields.some((f) => f.key === 'tags');
  const kind: Kind = pending ?? choice.kind;
  const complete = pending === null;

  useEffect(() => {
    onUnfinished?.(!complete);
  }, [complete, onUnfinished]);
  // Unmounting (a reload) leaves nothing unfinished behind.
  useEffect(() => () => onUnfinished?.(false), [onUnfinished]);
  const audience = complete ? formatAudience(choice) : '';
  const hidden = !canCount && audience !== 'all';
  const counted = !readOnly && !hidden;
  const { count, loading, error } = useAudienceCount(listKey, counted ? audience : '');

  const apply = (next: AudienceChoice) => {
    setChoice(next);
    setPending(null);
    onChange({ audience: formatAudience(next) });
  };
  const pick = (next: Kind) => {
    if (next === 'all') return apply({ kind: 'all' });
    if (next === choice.kind) return setPending(null);
    setPending(next);
  };

  const missing =
    choice.kind === 'segment' &&
    segments !== null &&
    !segments.some((s) => s.id === choice.segmentId);

  const tagMissing =
    choice.kind === 'tag' &&
    fields !== null &&
    hasTags &&
    !tagChoices.some((c) => c.value === choice.tag);

  const kinds: Kind[] = hasTags ? ['all', 'tag', 'segment'] : ['all', 'segment'];

  return (
    <section aria-label={t(copy.title)} className="space-y-2 border-b px-4 py-3">
      <p className="text-sm font-medium">{t(copy.title)}</p>
      <RadioGroup
        value={kind}
        onValueChange={(v) => pick(v as Kind)}
        disabled={readOnly}
        className="flex flex-wrap gap-4"
      >
        {kinds.map((k) => (
          <div key={k} className="flex items-center gap-2">
            <RadioGroupItem id={`${id}-${k}`} value={k} />
            <Label htmlFor={`${id}-${k}`}>{t(copy[k])}</Label>
          </div>
        ))}
      </RadioGroup>

      {kind === 'tag' && (
        <div className="flex items-center gap-2">
          <Label htmlFor={`${id}-tag-value`}>{t(copy.tag_label)}</Label>
          {tagChoices.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t(copy.no_tags)}</p>
          ) : (
            <NativeSelect
              id={`${id}-tag-value`}
              disabled={readOnly}
              value={choice.kind === 'tag' && !pending ? choice.tag : ''}
              onChange={(e) => e.target.value && apply({ kind: 'tag', tag: e.target.value })}
            >
              <option value="" disabled>
                —
              </option>
              {tagChoices.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.label}
                </option>
              ))}
            </NativeSelect>
          )}
        </div>
      )}

      {kind === 'segment' && (
        <div className="flex items-center gap-2">
          <Label htmlFor={`${id}-segment-value`}>{t(copy.segment_label)}</Label>
          {segmentsError !== null ? (
            <p role="alert" className="text-sm text-destructive">
              {segmentsError}
            </p>
          ) : segments !== null && segments.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t(copy.no_segments)}</p>
          ) : (
            <NativeSelect
              id={`${id}-segment-value`}
              disabled={readOnly}
              value={choice.kind === 'segment' && !pending && !missing ? choice.segmentId : ''}
              onChange={(e) =>
                e.target.value && apply({ kind: 'segment', segmentId: Number(e.target.value) })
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
          {t(copy.segment_missing)}
        </p>
      )}
      {tagMissing && (
        <p role="alert" className="text-sm text-destructive">
          {t(copy.tag_missing)}
        </p>
      )}
      {complete && !missing && hidden && !readOnly && (
        <p className="text-sm text-muted-foreground">{t(copy.count_hidden)}</p>
      )}
      {counted && complete && !missing && error !== null && !loading && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {counted && complete && !missing && (error === null || loading) && (
        <p className="text-sm text-muted-foreground" aria-live="polite">
          {count !== null && !loading ? t(copy.count, { count }) : t(copy.count_loading)}
        </p>
      )}
    </section>
  );
}
