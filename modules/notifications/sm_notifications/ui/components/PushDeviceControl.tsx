/** Browser Web Push subscribe/unsubscribe control for the current device. */

import { Button } from '@simple-module-py/ui/components/ui/button';
import { useEffect, useState } from 'react';

import { getPushConfig, subscribePush, unsubscribePush } from '../utils/api';
import { keys, useT } from '../utils/i18n';

interface Props {
  pushAvailable: boolean;
  vapidPublicKey: string;
}

function base64UrlToUint8Array(base64Url: string): Uint8Array<ArrayBuffer> {
  const pad = '='.repeat((4 - (base64Url.length % 4)) % 4);
  const raw = atob((base64Url + pad).replace(/-/g, '+').replace(/_/g, '/'));
  const buffer = new ArrayBuffer(raw.length);
  const bytes = new Uint8Array(buffer);
  for (let i = 0; i < raw.length; i += 1) {
    bytes[i] = raw.charCodeAt(i);
  }
  return bytes;
}

function browserSupportsPush(): boolean {
  return (
    typeof window !== 'undefined' &&
    'serviceWorker' in navigator &&
    'PushManager' in window &&
    'Notification' in window
  );
}

export function PushDeviceControl({ pushAvailable, vapidPublicKey }: Props) {
  const { t } = useT();
  const copy = keys.notifications.preferences;
  const supported = browserSupportsPush();
  const [subscribed, setSubscribed] = useState(false);
  const [count, setCount] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!pushAvailable || !supported) return;
    let live = true;
    void (async () => {
      try {
        const [reg, cfg] = await Promise.all([navigator.serviceWorker.ready, getPushConfig()]);
        const sub = await reg.pushManager.getSubscription();
        if (!live) return;
        setSubscribed(sub !== null);
        if (cfg.ok) setCount(cfg.data.subscriptions_count);
      } catch {
        // Ignore service-worker readiness errors on initial probe.
      }
    })();
    return () => {
      live = false;
    };
  }, [pushAvailable, supported]);

  async function enable() {
    if (busy || !vapidPublicKey) return;
    setBusy(true);
    setError(null);
    try {
      const permission = await Notification.requestPermission();
      if (permission !== 'granted') {
        setError(t(copy.push_permission_denied));
        return;
      }
      const reg = await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: base64UrlToUint8Array(vapidPublicKey),
      });
      const json = sub.toJSON();
      if (!json.endpoint || !json.keys?.p256dh || !json.keys?.auth) {
        setError(t(copy.push_failed));
        return;
      }
      const res = await subscribePush({
        endpoint: json.endpoint,
        keys: { p256dh: json.keys.p256dh, auth: json.keys.auth },
      });
      if (res.ok) {
        setSubscribed(true);
        setCount((prev) => prev + 1);
      } else {
        setError(res.detail ?? t(copy.push_failed));
      }
    } catch {
      setError(t(copy.push_failed));
    } finally {
      setBusy(false);
    }
  }

  async function disable() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const reg = await navigator.serviceWorker.ready;
      const sub = await reg.pushManager.getSubscription();
      if (sub) {
        const res = await unsubscribePush(sub.endpoint);
        if (!res.ok) {
          setError(res.detail ?? t(copy.push_failed));
          return;
        }
        await sub.unsubscribe();
      }
      setSubscribed(false);
      setCount((prev) => Math.max(0, prev - 1));
    } catch {
      setError(t(copy.push_failed));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="space-y-2">
      <h2 className="text-sm font-medium">{t(copy.push_heading)}</h2>
      {!pushAvailable ? (
        <p className="text-sm text-muted-foreground">{t(copy.push_unavailable)}</p>
      ) : !supported ? (
        <p className="text-sm text-muted-foreground">{t(copy.push_unsupported)}</p>
      ) : (
        <div className="space-y-2">
          <p className="text-sm text-muted-foreground">
            {t(subscribed ? copy.push_enabled_status : copy.push_disabled_status, { count })}
          </p>
          {error && (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          )}
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busy}
            aria-busy={busy}
            onClick={() => void (subscribed ? disable() : enable())}
          >
            {t(subscribed ? copy.push_disable : copy.push_enable)}
          </Button>
        </div>
      )}
    </section>
  );
}
