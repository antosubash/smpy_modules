/** Notification settings (`/notifications/preferences`, Inertia page `Notifications/Preferences`). */

import { Head, Link } from '@inertiajs/react';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { useLeaveGuard } from '@simple-module-py/ui/hooks/useLeaveGuard';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';
import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';

import { PreferencesGrid } from '../ui/components/PreferencesGrid';
import { getPreferences, INBOX_URL, savePreferences } from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import type { Channel, EmailMode, Preferences as Prefs } from '../ui/utils/types';

function isDirty(current: Prefs | null, saved: Prefs | null): boolean {
  if (!current || !saved) return false;
  if (current.email_mode !== saved.email_mode) return true;
  return current.kinds.some((k, i) => {
    const base = saved.kinds[i];
    return (
      !base ||
      base.channels.in_app !== k.channels.in_app ||
      base.channels.email !== k.channels.email
    );
  });
}

function Preferences() {
  const { t } = useT();
  const copy = keys.notifications.preferences;
  const [value, setValue] = useState<Prefs | null>(null);
  const [saved, setSaved] = useState<Prefs | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  const inFlight = useRef(false);
  // Preferences saves via JSON fetch (not an Inertia visit), so keep the leave guard active until it settles.
  const neverNavSaving = useRef(false);
  // Remember each kind's email state when "In the app" is toggled off, so toggling it back on restores it.
  const rememberedEmail = useRef<Record<string, boolean>>({});

  const allowPartialReload = useCallback(
    (visit: { method: string; only: string[]; preserveState: unknown; url: URL }) =>
      visit.method === 'get' &&
      visit.only.length > 0 &&
      visit.preserveState === true &&
      visit.url.pathname === window.location.pathname,
    [],
  );
  useLeaveGuard(isDirty(value, saved), t(copy.unsaved_changes), neverNavSaving, allowPartialReload);

  useEffect(() => {
    let live = true;
    void getPreferences().then((result) => {
      if (!live) return;
      if (result.ok) {
        setValue(result.data);
        setSaved(result.data);
        setLoadFailed(false);
        rememberedEmail.current = {};
      } else {
        setLoadFailed(true);
      }
    });
    return () => {
      live = false;
    };
  }, []);

  function toggle(kind: string, channel: Channel, on: boolean) {
    setValue(
      (prev) =>
        prev && {
          ...prev,
          kinds: prev.kinds.map((k) => {
            if (k.key !== kind) return k;
            const channels = { ...k.channels, [channel]: on };
            if (channel === 'in_app') {
              if (!on) {
                rememberedEmail.current[kind] = k.channels.email;
                channels.email = false;
              } else if (kind in rememberedEmail.current) {
                channels.email = rememberedEmail.current[kind] ?? false;
              }
            } else {
              delete rememberedEmail.current[kind];
            }
            return { ...k, channels };
          }),
        },
    );
  }

  async function save() {
    if (!value || inFlight.current) return;
    inFlight.current = true;
    setSaving(true);
    setError(null);
    let result: Awaited<ReturnType<typeof savePreferences>>;
    try {
      result = await savePreferences({
        email_mode: value.email_mode,
        kinds: value.kinds.map((k) => ({ key: k.key, channels: k.channels })),
      });
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
    if (result.ok) {
      setValue(result.data);
      setSaved(result.data);
      rememberedEmail.current = {};
      toast.success(t(copy.saved));
    } else {
      setError(result.detail ?? t(copy.save_failed));
    }
  }

  return (
    <>
      <Head title={t(keys.notifications.page.preferences_title)} />
      <PageShell
        title={t(keys.notifications.page.preferences_title)}
        description={t(keys.notifications.page.preferences_subtitle)}
        actions={
          <Link href={INBOX_URL} className="text-sm underline">
            {t(copy.back)}
          </Link>
        }
      >
        <div className="space-y-5">
          {(error ?? (loadFailed ? t(copy.load_failed) : null)) && (
            <p role="alert" className="text-sm text-destructive">
              {error ?? t(copy.load_failed)}
            </p>
          )}
          {value && (
            <>
              <PreferencesGrid
                value={value}
                onMode={(mode: EmailMode) => setValue({ ...value, email_mode: mode })}
                onToggle={toggle}
              />
              <Button
                type="button"
                onClick={() => void save()}
                disabled={saving}
                aria-busy={saving}
              >
                {t(copy.save)}
              </Button>
            </>
          )}
        </div>
      </PageShell>
    </>
  );
}

Preferences.layout = [AuthenticatedLayout];
export default Preferences;
