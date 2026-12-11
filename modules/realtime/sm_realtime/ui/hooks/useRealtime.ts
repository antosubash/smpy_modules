import { router, usePage } from '@inertiajs/react';
import { useEffect, useRef, useState } from 'react';
import {
  RealtimeManager,
  type RealtimeStatus,
  type RealtimeSubscription,
} from '../realtime/manager';
import { createSerialReload } from '../realtime/serialReload';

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
// Inertia v3 reload already preserves scroll and state.
const serialReload = createSerialReload(
  (only, handlers) => router.reload({ only, preserveErrors: true, ...handlers }),
  () => window.location.pathname,
);
let singleton: { url: string; throttleMs: number; manager: RealtimeManager } | undefined;
let listening = false;
let restoredUrl: string | null = null;
const inFlightFullVisits = new Set<object>();
let stopPageShowListener: (() => void) | undefined;

function attachPageShowListener() {
  if (stopPageShowListener || typeof window === 'undefined') return;
  const onPageShow = (event: PageTransitionEvent) => {
    if (event.persisted) singleton?.manager.resync();
  };
  window.addEventListener('pageshow', onPageShow);
  stopPageShowListener = () => {
    window.removeEventListener('pageshow', onPageShow);
    stopPageShowListener = undefined;
  };
}

function detachPageShowListenerIfIdle() {
  if (!singleton?.manager.hasSubscribers) {
    stopPageShowListener?.();
  }
}

export function realtimeHeaders(): RealtimeHeaders {
  const id = singleton?.manager.streamId;
  return id ? { 'X-SM-Realtime-Stream': id } : {};
}

function getRealtimeManager(url: string, throttleMs: number): RealtimeManager {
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
        reload: serialReload.reload,
      }),
    };
  }
  if (!listening && typeof document !== 'undefined') {
    router.on('before', (event) => {
      const { visit } = event.detail;
      visit.headers = { ...visit.headers, ...realtimeHeaders() };
      // Track only non-prefetch full visits so prefetches and partial reloads
      // cannot clear restore state for a still-pending Suspense subscriber.
      if (!visit.prefetch && !visit.only?.length) inFlightFullVisits.add(visit);
      // A filter or page change on the same component would otherwise race
      // a slower realtime reload, which Inertia would apply last.
      serialReload.visitStarting(visit);
    });
    router.on('finish', (event) => {
      inFlightFullVisits.delete(event.detail.visit);
      serialReload.visitFinished(event.detail.visit);
    });
    router.on('navigate', (event) => {
      if (event.detail.type === 'history') {
        restoredUrl = event.detail.page?.url ?? null;
        singleton?.manager.resync();
      } else if (event.detail.type === 'initial') {
        restoredUrl = null;
      } else if (event.detail.type === 'visit' && inFlightFullVisits.size > 0) {
        restoredUrl = null;
      }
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
  const page = usePage<{ realtime?: RealtimeProps }>();
  const props = page.props.realtime;
  const url = props?.enabled ? props.url : undefined;
  const delay = props?.throttleMs ?? DEFAULT_THROTTLE_MS;
  const [status, setStatus] = useState<RealtimeStatus>('idle');
  const current = useRef({ only, onEvent });
  const pageUrlRef = useRef(page.url);
  pageUrlRef.current = page.url;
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
    const manager = getRealtimeManager(url, delay);
    const unsubscribe = manager.subscribe(
      {
        channel,
        key,
        get only() {
          return current.current.only;
        },
        onEvent: (event) => current.current.onEvent?.(event),
      },
      { resync: restoredUrl !== null && pageUrlRef.current === restoredUrl },
    );
    attachPageShowListener();
    cleanup.current?.();
    setStatus(manager.status);
    const stopListening = manager.onStatus(setStatus);
    cleanup.current = () => {
      stopListening();
      unsubscribe();
      detachPageShowListenerIfIdle();
    };
  }, [url, delay, channel, key]);

  return { status: url ? status : 'idle' };
}
