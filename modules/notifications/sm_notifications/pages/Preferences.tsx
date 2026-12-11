/** Notification settings (`/notifications/preferences`, Inertia page `Notifications/Preferences`). */

import { Head, Link } from '@inertiajs/react';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';
import { useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';

import { PreferencesGrid } from '../ui/components/PreferencesGrid';
import { getPreferences, INBOX_URL, savePreferences } from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import type { Channel, EmailMode, Preferences as Prefs } from '../ui/utils/types';

function Preferences() {
  const { t } = useT();
  const copy = keys.notifications.preferences;
  const [value, setValue] = useState<Prefs | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const inFlight = useRef(false);

  useEffect(() => {
    let live = true;
    void getPreferences().then((result) => {
      if (!live) return;
      if (result.ok) setValue(result.data);
      else setError(t(copy.load_failed));
    });
    return () => {
      live = false;
    };
  }, [t, copy.load_failed]);

  function toggle(kind: string, channel: Channel, on: boolean) {
    setValue(
      (prev) =>
        prev && {
          ...prev,
          kinds: prev.kinds.map((k) => {
            if (k.key !== kind) return k;
            const channels = { ...k.channels, [channel]: on };
            // Off in the app means no email either (the server stores it so too).
            if (!channels.in_app) channels.email = false;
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
          {error && (
            <p role="alert" className="text-sm text-destructive">
              {error}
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
