/** Browser Web Push subscribe/unsubscribe control for the current device. */

import { Button } from '@simple-module-py/ui/components/ui/button';
import { useEffect, useState } from 'react';

import {
  listPushSubscriptions,
  PUSH_SW_SCOPE,
  PUSH_SW_URL,
  subscribePush,
  unsubscribePush,
} from '../utils/api';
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

function isNotificationsRegistration(reg: ServiceWorkerRegistration | undefined): boolean {
  if (!reg) return false;
  const worker = reg.active ?? reg.waiting ?? reg.installing;
  return Boolean(worker?.scriptURL.endsWith(PUSH_SW_URL));
}

async function existingRegistration(): Promise<ServiceWorkerRegistration | undefined> {
  const reg = await navigator.serviceWorker.getRegistration(PUSH_SW_SCOPE);
  return isNotificationsRegistration(reg) ? reg : undefined;
}

async function waitForActive(reg: ServiceWorkerRegistration): Promise<ServiceWorkerRegistration> {
  if (reg.active) return reg;
  const pending = reg.installing ?? reg.waiting;
  if (!pending) return reg;
  await new Promise<void>((resolve, reject) => {
    const onState = () => {
      if (pending.state === 'activated') {
        pending.removeEventListener('statechange', onState);
        resolve();
      } else if (pending.state === 'redundant') {
        pending.removeEventListener('statechange', onState);
        reject(new Error('Service worker failed to activate'));
      }
    };
    pending.addEventListener('statechange', onState);
    onState();
  });
  return reg;
}

async function ensureRegistration(): Promise<ServiceWorkerRegistration> {
  const raw = await navigator.serviceWorker.getRegistration(PUSH_SW_SCOPE);
  if (raw && !isNotificationsRegistration(raw)) {
    const scopePath = new URL(raw.scope, window.location.origin).pathname;
    if (scopePath === PUSH_SW_SCOPE) {
      throw new Error('Another service worker already owns the notifications scope');
    }
  }
  const existing = raw && isNotificationsRegistration(raw) ? raw : undefined;
  const reg =
    existing ?? (await navigator.serviceWorker.register(PUSH_SW_URL, { scope: PUSH_SW_SCOPE }));
  return waitForActive(reg);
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
        const [reg, subsRes] = await Promise.all([existingRegistration(), listPushSubscriptions()]);
        const browserSub = reg ? await reg.pushManager.getSubscription() : null;
        if (!live) return;
        if (subsRes.ok) {
          const items = subsRes.data.items;
          setCount(items.length);
          const matched =
            browserSub !== null && items.some((item) => item.endpoint === browserSub.endpoint);
          setSubscribed(matched);
        } else {
          setSubscribed(false);
        }
      } catch {
        // Ignore service-worker readiness errors on initial probe.
      }
    })();
    return () => {
      live = false;
    };
  }, [pushAvailable, supported]);

  async function refreshCount(): Promise<void> {
    const subsRes = await listPushSubscriptions();
    if (subsRes.ok) setCount(subsRes.data.items.length);
  }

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
      const reg = await ensureRegistration();
      const sub =
        (await reg.pushManager.getSubscription()) ??
        (await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: base64UrlToUint8Array(vapidPublicKey),
        }));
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
        await refreshCount();
      } else {
        setError(t(copy.push_failed));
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
      const reg = await existingRegistration();
      const sub = reg ? await reg.pushManager.getSubscription() : null;
      if (sub) {
        const res = await unsubscribePush(sub.endpoint);
        if (!res.ok) {
          setError(t(copy.push_failed));
          return;
        }
        await sub.unsubscribe();
      }
      setSubscribed(false);
      await refreshCount();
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
