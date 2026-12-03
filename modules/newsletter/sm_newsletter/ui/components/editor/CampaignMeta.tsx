/**
 * The campaign's own fields: name, subject, preview text, sender name and
 * reply-to. Saved through `useCampaignEditor().saveMeta`, with the body's
 * debounce, so a burst of typing in both is one PATCH.
 *
 * The form keeps what is typed itself rather than reading the campaign back:
 * an autosave answer that lands mid-word would otherwise rewind the input.
 * Limits match `web/schemas/campaigns.py`.
 */

import { Input } from '@simple-module-py/ui/components/ui/input';
import { Label } from '@simple-module-py/ui/components/ui/label';
import { useEffect, useId, useRef, useState } from 'react';

import type { DraftMetaSync, MetaPatch } from '../../hooks/useCampaignEditor';
import { keys, useT } from '../../utils/i18n';
import type { Block, CampaignDetail } from '../../utils/types';
import { SuggestFieldSlot } from './aiRegistry';

const copy = keys.newsletter.editor.meta;

type MetaField = Exclude<keyof MetaPatch, 'audience'>;

const FIELDS: { name: MetaField; label: string; hint?: string; max: number; type?: string }[] = [
  { name: 'name', label: copy.name, max: 200 },
  { name: 'subject', label: copy.subject, max: 300 },
  { name: 'preheader', label: copy.preheader, hint: copy.preheader_hint, max: 300 },
  { name: 'from_name', label: copy.from_name, hint: copy.from_name_hint, max: 200 },
  { name: 'reply_to', label: copy.reply_to, hint: copy.reply_to_hint, max: 254, type: 'email' },
];

/** What a field sends: an optional sender field left blank is `null` (the
 *  settings' value applies). A blank name, and a reply-to the input itself
 *  finds invalid (`foo@` mid-typing), are not sent at all: the server would
 *  refuse the whole PATCH, and the body edits riding with it. */
export function toPatch(name: MetaField, value: string, valid = true): MetaPatch | null {
  if (!valid) return null;
  if (name === 'from_name' || name === 'reply_to') {
    return { [name]: value.trim() === '' ? null : value };
  }
  if (name === 'name' && value.trim() === '') return null;
  return { [name]: value };
}

/** Closer to the server's `EmailStr` than the browser's `type=email` (which
 *  accepts `a@b`, `.a@b.io`, `a@b.1`): a value the server refuses would make it
 *  refuse the whole PATCH. Stricter on international domains, never looser. */
const EMAIL = /^[^\s@.]+(\.[^\s@.]+)*@([A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z]+$/;

export function isReplyTo(value: string): boolean {
  return value.trim() === '' || EMAIL.test(value);
}

/** Why a typed value cannot be saved, as a catalogue key; null when it can. */
export function fieldError(name: MetaField, value: string, valid = true): string | null {
  if (name === 'name' && value.trim() === '') return copy.name_required;
  if (!valid) return copy.reply_to_invalid;
  return null;
}

/** Normalize line breaks and control chars (C0, DEL, C1, U+2028/U+2029) to single spaces
 *  so an accepted AI suggestion never breaks the server's header-injection check. */
export function sanitizeHeaderInput(value: string, maxLength = 300): string {
  let out = '';
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    const isControl =
      code <= 0x1f || (code >= 0x7f && code <= 0x9f) || code === 0x2028 || code === 0x2029;
    out += isControl ? ' ' : value[i];
  }
  return out.replace(/\s+/g, ' ').trim().slice(0, maxLength).trim();
}

interface CampaignMetaProps {
  campaign: CampaignDetail;
  readOnly: boolean;
  body?: Block[];
  metaSync?: DraftMetaSync | null;
  onChange: (patch: MetaPatch) => void;
  /** A field's value cannot be saved (true) or was fixed (false). */
  onInvalid?: (field: MetaField, invalid: boolean) => void;
}

export function CampaignMeta({
  campaign,
  readOnly,
  body,
  metaSync,
  onChange,
  onInvalid,
}: CampaignMetaProps) {
  const { t } = useT();
  const idPrefix = useId();
  const [values, setValues] = useState<Record<MetaField, string>>(() => ({
    name: campaign.name,
    subject: campaign.subject,
    preheader: campaign.preheader,
    from_name: campaign.from_name ?? '',
    reply_to: campaign.reply_to ?? '',
  }));

  const [errors, setErrors] = useState<Partial<Record<MetaField, string>>>({});

  // A remount (card refresh, reload) drops the typed value and its message, so the
  // editor must not keep counting that field as unsaveable.
  const reported = useRef(new Set<MetaField>());
  useEffect(() => {
    const pending = reported.current;
    return () => {
      for (const field of pending) onInvalid?.(field, false);
    };
  }, [onInvalid]);

  // Sync subject/preheader from an accepted AI draft without remounting the form,
  // preserving unfinished edits in other fields (name, reply-to, etc.).
  useEffect(() => {
    if (!metaSync) return;
    setValues((v) => ({
      ...v,
      ...(metaSync.subject !== undefined ? { subject: metaSync.subject } : {}),
      ...(metaSync.preheader !== undefined ? { preheader: metaSync.preheader } : {}),
    }));
  }, [metaSync]);

  function change(name: MetaField, input: HTMLInputElement) {
    const value = input.value;
    setValues((v) => ({ ...v, [name]: value }));
    const valid = input.checkValidity() && (name !== 'reply_to' || isReplyTo(value));
    const problem = fieldError(name, value, valid);
    setErrors((e) => ({ ...e, [name]: problem ?? undefined }));
    if (problem) reported.current.add(name);
    else reported.current.delete(name);
    onInvalid?.(name, problem !== null);
    const patch = toPatch(name, value, valid);
    if (patch) onChange(patch);
  }

  function applySuggestion(name: 'subject' | 'preheader', value: string) {
    const field = FIELDS.find((f) => f.name === name);
    const sanitized = sanitizeHeaderInput(value, field?.max ?? 300);
    setValues((v) => ({ ...v, [name]: sanitized }));
    const patch = toPatch(name, sanitized, true);
    if (patch) onChange(patch);
  }

  return (
    <section aria-label={t(copy.title)} className="grid gap-3 border-b px-4 py-3 md:grid-cols-5">
      {FIELDS.map((field) => {
        const id = `${idPrefix}-${field.name}`;
        return (
          <div key={field.name} className="space-y-1">
            <div className="flex items-center justify-between gap-2">
              <Label htmlFor={id}>{t(field.label)}</Label>
              {!readOnly && (field.name === 'subject' || field.name === 'preheader') && body && (
                <SuggestFieldSlot
                  field={field.name}
                  body={body}
                  subject={values.subject}
                  preheader={values.preheader}
                  disabled={readOnly}
                  onApply={(value) => applySuggestion(field.name as 'subject' | 'preheader', value)}
                />
              )}
            </div>
            <Input
              id={id}
              type={field.type ?? 'text'}
              value={values[field.name]}
              maxLength={field.max}
              readOnly={readOnly}
              aria-invalid={errors[field.name] ? true : undefined}
              aria-describedby={
                [errors[field.name] ? `${id}-error` : '', field.hint ? `${id}-hint` : '']
                  .filter(Boolean)
                  .join(' ') || undefined
              }
              onChange={(e) => change(field.name, e.target)}
            />
            {errors[field.name] && (
              <p id={`${id}-error`} role="alert" className="text-xs text-destructive">
                {t(errors[field.name] as string)}
              </p>
            )}
            {field.hint && (
              <p id={`${id}-hint`} className="text-xs text-muted-foreground">
                {t(field.hint)}
              </p>
            )}
          </div>
        );
      })}
    </section>
  );
}
