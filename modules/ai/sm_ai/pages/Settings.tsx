import { Head } from '@inertiajs/react';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { toast } from 'sonner';

import { GuardrailsCard } from '../ui/components/GuardrailsCard';
import { NetworkCard } from '../ui/components/NetworkCard';
import { SlotCard } from '../ui/components/SlotCard';
import {
  type AiSettingsOut,
  type AiSlot,
  type GuardrailValues,
  listModels,
  loadSettings,
  missingBaseUrl,
  type SlotValues,
  saveSettings,
  type TestResult,
  testSlot,
} from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';

const emptySlot = (): SlotValues => ({
  provider: '',
  model: '',
  base_url: '',
  api_key: '',
  clear_key: false,
});

const emptySlots = (): Record<AiSlot, SlotValues> => ({
  chat: emptySlot(),
  fast: emptySlot(),
  vision: emptySlot(),
  embedding: emptySlot(),
});

const emptyTests = (): Record<AiSlot, TestResult | null> => ({
  chat: null,
  fast: null,
  vision: null,
  embedding: null,
});

const defaultGuardrails = (): GuardrailValues => ({
  agent_max_requests: 12,
  agent_max_tokens: 32000,
  agent_request_timeout_seconds: 120,
  thread_retention_days: 90,
  max_attachment_bytes: 4 * 1024 * 1024,
  max_attachments_per_turn: 4,
});

const slotFrom = (provider: string, model: string, base_url: string, dim?: number): SlotValues => ({
  provider,
  model,
  base_url,
  api_key: '',
  clear_key: false,
  ...(dim !== undefined ? { dim } : {}),
});

function fromSettings(s: AiSettingsOut): {
  slots: Record<AiSlot, SlotValues>;
  guardrails: GuardrailValues;
} {
  return {
    slots: {
      chat: slotFrom(s.chat_provider, s.chat_model, s.chat_base_url),
      fast: slotFrom(s.fast_provider, s.fast_model, s.fast_base_url),
      vision: slotFrom(s.vision_provider, s.vision_model, s.vision_base_url),
      embedding: slotFrom(
        s.embedding_provider,
        s.embedding_model,
        s.embedding_base_url,
        s.embedding_dim,
      ),
    },
    guardrails: {
      agent_max_requests: s.agent_max_requests,
      agent_max_tokens: s.agent_max_tokens,
      agent_request_timeout_seconds: s.agent_request_timeout_seconds,
      thread_retention_days: s.thread_retention_days,
      max_attachment_bytes: s.max_attachment_bytes,
      max_attachments_per_turn: s.max_attachments_per_turn,
    },
  };
}

// Field-by-field, not JSON.stringify: serialized equality is key-order and
// missing-vs-undefined sensitive (chat slots carry no `dim`).
const isDirty = (slot: SlotValues, saved: SlotValues) =>
  slot.provider !== saved.provider ||
  slot.model !== saved.model ||
  slot.base_url !== saved.base_url ||
  slot.api_key !== '' ||
  slot.clear_key ||
  (slot.dim ?? 0) !== (saved.dim ?? 0);

const SLOT_ORDER: readonly AiSlot[] = ['chat', 'fast', 'vision', 'embedding'];

/** `can_allow_private`: the viewer holds settings.edit (the view computes it). */
function Settings({ can_allow_private = false }: { can_allow_private?: boolean }) {
  const { t } = useT();
  const [loaded, setLoaded] = useState<AiSettingsOut | null>(null);
  const [slots, setSlots] = useState<Record<AiSlot, SlotValues>>(emptySlots);
  const [guardrails, setGuardrails] = useState<GuardrailValues>(defaultGuardrails);
  const [allowPrivate, setAllowPrivate] = useState(false);
  const [busy, setBusy] = useState(false);
  const [tests, setTests] = useState<Record<AiSlot, TestResult | null>>(emptyTests);
  const [testing, setTesting] = useState<AiSlot | null>(null);
  const [error, setError] = useState<string | null>(null);

  // One hydration path for both the initial load and the post-save read-back,
  // so the editable state cannot drift from `loaded` in just one of them.
  const hydrate = useCallback((s: AiSettingsOut) => {
    setLoaded(s);
    const parsed = fromSettings(s);
    setSlots(parsed.slots);
    setGuardrails(parsed.guardrails);
    setAllowPrivate(s.allow_private_base_url);
  }, []);

  useEffect(() => {
    loadSettings()
      .then(hydrate)
      .catch((err) => setError((err as Error).message));
  }, [hydrate]);

  async function run(work: () => Promise<void>, errorMsg: string) {
    setBusy(true);
    try {
      await work();
    } catch (err) {
      toast.error(
        t(keys.ai.settings.error_with_reason, {
          message: errorMsg,
          reason: (err as Error).message,
        }),
      );
    } finally {
      setBusy(false);
    }
  }

  const save = () => {
    if (SLOT_ORDER.some((slot) => missingBaseUrl(slots[slot]))) {
      toast.error(
        t(keys.ai.settings.error_with_reason, {
          message: t(keys.ai.settings.save_failed),
          reason: t(keys.ai.card.base_url_missing),
        }),
      );
      return;
    }
    return run(async () => {
      hydrate(
        await saveSettings(
          slots.chat,
          slots.embedding,
          can_allow_private ? allowPrivate : undefined,
          { fast: slots.fast, vision: slots.vision, guardrails },
        ),
      );
      setTests(emptyTests());
      toast.success(t(keys.ai.settings.saved));
    }, t(keys.ai.settings.save_failed));
  };

  const saved = useMemo(() => (loaded ? fromSettings(loaded) : null), [loaded]);
  const networkDirty = loaded !== null && allowPrivate !== loaded.allow_private_base_url;

  const setSlot = (slot: AiSlot) => (next: SlotValues) =>
    setSlots((prev) => ({ ...prev, [slot]: next }));

  const test = (slot: AiSlot) => {
    setTests((prev) => ({ ...prev, [slot]: null }));
    setTesting(slot);
    return run(async () => {
      try {
        const result = await testSlot(slot);
        setTests((prev) => ({ ...prev, [slot]: result }));
      } finally {
        setTesting(null);
      }
    }, t(keys.ai.settings.test_failed));
  };

  const slotMeta: Record<
    AiSlot,
    { titleKey: string; descKey: string; optional: boolean; hasKey: (s: AiSettingsOut) => boolean }
  > = {
    chat: {
      titleKey: keys.ai.slots.chat_title,
      descKey: keys.ai.slots.chat_description,
      optional: false,
      hasKey: (s) => s.has_chat_api_key,
    },
    fast: {
      titleKey: keys.ai.slots.fast_title,
      descKey: keys.ai.slots.fast_description,
      optional: true,
      hasKey: (s) => s.has_fast_api_key,
    },
    vision: {
      titleKey: keys.ai.slots.vision_title,
      descKey: keys.ai.slots.vision_description,
      optional: true,
      hasKey: (s) => s.has_vision_api_key,
    },
    embedding: {
      titleKey: keys.ai.slots.embedding_title,
      descKey: keys.ai.slots.embedding_description,
      optional: true,
      hasKey: (s) => s.has_embedding_api_key,
    },
  };

  return (
    <>
      <Head title={t(keys.ai.settings.head_title)} />
      <PageShell title={t(keys.ai.settings.title)} description={t(keys.ai.settings.description)}>
        {error && <p className="text-sm text-destructive">{error}</p>}
        {!loaded && !error && (
          <p className="text-sm text-muted-foreground">{t(keys.ai.settings.loading)}</p>
        )}
        {loaded && saved && (
          <div className="space-y-6">
            {SLOT_ORDER.map((slot) => {
              const meta = slotMeta[slot];
              return (
                <SlotCard
                  key={slot}
                  title={t(meta.titleKey)}
                  description={t(meta.descKey)}
                  idPrefix={`ai-${slot}`}
                  providers={
                    slot === 'embedding' ? loaded.embedding_providers : loaded.chat_providers
                  }
                  optionalSlot={meta.optional}
                  values={slots[slot]}
                  hasStoredKey={meta.hasKey(loaded)}
                  dirty={networkDirty || isDirty(slots[slot], saved.slots[slot])}
                  busy={busy}
                  testing={testing === slot}
                  testResult={tests[slot]}
                  onChange={setSlot(slot)}
                  onTest={() => test(slot)}
                  onLoadModels={() => listModels(slot)}
                />
              );
            })}
            <GuardrailsCard values={guardrails} busy={busy} onChange={setGuardrails} />
            <NetworkCard
              allowPrivate={allowPrivate}
              canChange={can_allow_private}
              busy={busy}
              onChange={setAllowPrivate}
            />
            <Button type="button" disabled={busy} onClick={save}>
              {t(keys.ai.settings.save)}
            </Button>
          </div>
        )}
      </PageShell>
    </>
  );
}

Settings.layout = [AuthenticatedLayout];
export default Settings;
