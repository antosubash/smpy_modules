import { router, usePage } from '@inertiajs/react';
import { useEffect, useRef, useState } from 'react';
import {
  RealtimeManager,
  type RealtimeStatus,
  type RealtimeSubscription,
} from '../realtime/manager';

export type RealtimeProps = {
  enabled: boolean;
  url: string;
  throttleMs?: number;
};

// The reload throttle is the server's `client_throttle_ms` setting: one
// EventSource serves every hook in the tab, so a per-hook value would conflict.
export type UseRealtimeOptions = RealtimeSubscription;
export type UseRealtimeResult = { status: RealtimeStatus };
export type RealtimeHeaders = { 'X-SM-Realtime-Stream'?: string };

const DEFAULT_THROTTLE_MS = 1000;
let singleton: { url: string; throttleMs: number; manager: RealtimeManager } | undefined;
let listening = false;

export function realtimeHeaders(): RealtimeHeaders {
  const id = singleton?.manager.streamId;
  return id ? { 'X-SM-Realtime-Stream': id } : {};
}

export function getRealtimeManager(props: RealtimeProps): RealtimeManager {
  const { url, throttleMs = DEFAULT_THROTTLE_MS } = props;
  if (
    !singleton ||
    singleton.url !== url ||
    (!singleton.manager.hasSubscribers && singleton.throttleMs !== throttleMs)
  ) {
    singleton?.manager.dispose();
    singleton = {
      url,
      throttleMs,
      manager: new RealtimeManager({
        url,
        throttleMs,
        // Inertia v3 reload already preserves scroll and state.
        reload: (only) => router.reload({ only }),
      }),
    };
  }
  if (!listening && typeof document !== 'undefined') {
    router.on('before', (event) => {
      const { visit } = event.detail;
      visit.headers = { ...visit.headers, ...realtimeHeaders() };
    });
    listening = true;
  }
  return singleton.manager;
}

export function useRealtime({
  channel,
  key,
  only,
  onEvent,
}: UseRealtimeOptions): UseRealtimeResult {
  const props = usePage<{ realtime?: RealtimeProps }>().props.realtime;
  const url = props?.enabled ? props.url : undefined;
  const delay = props?.throttleMs ?? DEFAULT_THROTTLE_MS;
  const [status, setStatus] = useState<RealtimeStatus>('idle');
  const current = useRef({ only, onEvent });
  const cleanup = useRef<() => void>(undefined);

  useEffect(() => {
    current.current = { only, onEvent };
  }, [only, onEvent]);

  useEffect(() => () => cleanup.current?.(), []);

  useEffect(() => {
    if (!url) {
      cleanup.current?.();
      cleanup.current = undefined;
      setStatus('idle');
      return;
    }
    const manager = getRealtimeManager({ enabled: true, url, throttleMs: delay });
    const unsubscribe = manager.subscribe({
      channel,
      key,
      get only() {
        return current.current.only;
      },
      onEvent: (event) => current.current.onEvent?.(event),
    });
    cleanup.current?.();
    setStatus(manager.status);
    const stopListening = manager.onStatus(setStatus);
    cleanup.current = () => {
      stopListening();
      unsubscribe();
    };
  }, [url, delay, channel, key]);

  return { status: url ? status : 'idle' };
}
