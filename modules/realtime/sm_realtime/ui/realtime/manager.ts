import { type InvalidateEvent, readData, readInvalidation } from './events';
import { createThrottle } from './throttle';

export type { InvalidateEvent } from './events';

const MAX_RETRY_MS = 30_000;
// Match the server's query parser so unusable topics cannot fill the URL.
const MAX_TOPICS = 32;
const CHANNEL = /^[a-z][a-z0-9_.-]{0,63}$/;
const KEY = /^[A-Za-z0-9_.:-]{1,128}$/;
// A same-page Inertia visit remounts the page: its subscriptions end and
// start again. Keep the stream and their pending reloads across that gap.
const REMOUNT_GRACE_MS = 1000;

const topicOf = ({ channel, key }: RealtimeSubscription) =>
  key === undefined ? channel : `${channel}:${key}`;
// A remount brings back the same topic with the same props.
const remountKey = (sub: RealtimeSubscription) => `${topicOf(sub)} ${[...sub.only].sort()}`;
const matches = ({ channel, key }: RealtimeSubscription, event: InvalidateEvent) =>
  channel === event.channel && (key === undefined || key === event.key);

type Orphan = { sub: RealtimeSubscription; props: Set<string>; at: number };

export type RealtimeStatus = 'idle' | 'connecting' | 'open' | 'closed';

export type RealtimeSubscription = {
  channel: string;
  key?: string;
  only: string[];
  onEvent?: (event: InvalidateEvent) => void;
};

export type RealtimeManagerOptions = {
  url: string;
  throttleMs: number;
  reload: (only: string[]) => void;
  EventSourceImpl?: typeof EventSource;
  random?: () => number;
};

export class RealtimeManager {
  private readonly subscribers = new Map<symbol, RealtimeSubscription>();
  private readonly pendingProps = new Map<symbol, Set<string>>();
  private readonly listeners = new Set<(status: RealtimeStatus) => void>();
  // Recently ended subscriptions, by remountKey, with the props they still owe.
  private readonly orphaned = new Map<string, Orphan>();
  private idle?: ReturnType<typeof setTimeout>;
  private source?: EventSource;
  private connectedUrl?: string;
  private pendingUrl?: string;
  private debounce?: ReturnType<typeof setTimeout>;
  private retry?: ReturnType<typeof setTimeout>;
  private throttle?: ReturnType<typeof createThrottle<symbol>>;
  private attempt = 0;
  private openedAt?: number;
  private hasHello = false;
  private currentStatus: RealtimeStatus = 'idle';
  private currentStreamId: string | null = null;

  constructor(private readonly options: RealtimeManagerOptions) {}

  get status(): RealtimeStatus {
    return this.currentStatus;
  }

  get streamId(): string | null {
    return this.currentStreamId;
  }

  get hasSubscribers(): boolean {
    return this.subscribers.size > 0;
  }

  subscribe(subscription: RealtimeSubscription): () => void {
    clearTimeout(this.idle);
    this.idle = undefined;
    const id = Symbol();
    this.subscribers.set(id, subscription);
    this.throttle ??= createThrottle<symbol>(
      this.options.throttleMs,
      (ids) => {
        const only = new Set<string>();
        for (const id of ids) {
          for (const prop of this.pendingProps.get(id) ?? []) only.add(prop);
          this.pendingProps.delete(id);
        }
        if (only.size) this.options.reload([...only]);
      },
      () => globalThis.document?.hidden ?? false,
    );
    const key = remountKey(subscription);
    this.pruneOrphans();
    const carried = this.orphaned.get(key);
    this.orphaned.delete(key);
    if (carried?.props.size) this.reloadSubscriptions([[id, subscription]], [...carried.props]);
    this.updateTopics();
    return () => {
      if (!this.subscribers.delete(id)) return;
      this.pruneOrphans();
      const orphan = this.orphaned.get(key) ?? { sub: subscription, props: new Set<string>(), at: 0 };
      for (const prop of this.pendingProps.get(id) ?? []) orphan.props.add(prop);
      orphan.at = performance.now();
      this.orphaned.set(key, orphan);
      this.pendingProps.delete(id);
      this.throttle?.discard(id);
      this.updateTopics();
    };
  }

  onStatus(callback: (status: RealtimeStatus) => void): () => void {
    this.listeners.add(callback);
    return () => this.listeners.delete(callback);
  }

  private pruneOrphans() {
    const now = performance.now();
    for (const [key, { at }] of this.orphaned) {
      if (now - at > REMOUNT_GRACE_MS) this.orphaned.delete(key);
    }
  }

  dispose(): void {
    this.subscribers.clear();
    this.stop();
    this.listeners.clear();
  }

  private setStatus(status: RealtimeStatus) {
    if (this.currentStatus === status) return;
    this.currentStatus = status;
    for (const listener of this.listeners) listener(status);
  }

  private streamUrl() {
    const topics = new Set<string>();
    for (const sub of this.subscribers.values()) {
      if (!CHANNEL.test(sub.channel) || (sub.key !== undefined && !KEY.test(sub.key))) continue;
      topics.add(topicOf(sub));
    }
    const query = [...topics]
      .sort()
      .slice(0, MAX_TOPICS)
      .map((topic) => `c=${encodeURIComponent(topic).replaceAll('%3A', ':')}`)
      .join('&');
    const url = this.options.url;
    return `${url}${url.includes('?') ? '&' : '?'}${query}`;
  }

  private updateTopics() {
    if (!this.hasSubscribers) {
      this.cancelDebounce();
      this.idle ??= setTimeout(() => {
        this.idle = undefined;
        if (!this.hasSubscribers) this.stop();
      }, REMOUNT_GRACE_MS);
      return;
    }
    if (this.retry !== undefined) return;
    const url = this.streamUrl();
    if (url === this.pendingUrl) return;
    this.cancelDebounce();
    if (url !== this.connectedUrl) {
      this.pendingUrl = url;
      this.debounce = setTimeout(() => {
        this.cancelDebounce();
        this.connect();
      }, 250);
    }
  }

  private connect() {
    this.resetBackoffIfStable();
    this.closeSource();
    const Source = this.options.EventSourceImpl ?? globalThis.EventSource;
    if (!Source) {
      this.setStatus('closed');
      return;
    }
    const url = this.streamUrl();
    const source = new Source(url);
    this.source = source;
    this.connectedUrl = url;
    this.setStatus('connecting');

    source.addEventListener('hello', (event) => {
      if (source !== this.source) return;
      const data = readData(event);
      if (typeof data?.stream !== 'string') return;
      const shouldReload = this.hasHello || data.reconnected === true;
      this.hasHello = true;
      this.openedAt = performance.now();
      this.currentStreamId = data.stream;
      this.setStatus('open');
      if (shouldReload) this.reloadSubscriptions();
    });
    source.addEventListener('invalidate', (event) => {
      if (source !== this.source) return;
      const invalidation = readInvalidation(event);
      if (invalidation) this.invalidate(invalidation);
    });
    source.addEventListener('resync', () => {
      if (source === this.source) this.reloadSubscriptions();
    });
    source.addEventListener('bye', () => {
      if (source === this.source) this.scheduleRetry();
    });
    source.onerror = () => {
      if (source !== this.source) return;
      this.currentStreamId = null;
      if (source.readyState === Source.CLOSED) this.scheduleRetry();
      else {
        this.resetBackoffIfStable();
        this.openedAt = undefined;
        this.setStatus('connecting');
      }
    };
  }

  private invalidate(event: InvalidateEvent) {
    const matching = [...this.subscribers].filter(([, sub]) => matches(sub, event));
    this.reloadSubscriptions(matching, event.only);
    // A page mid-remount still owes this reload to its next subscription.
    this.pruneOrphans();
    for (const { sub, props } of this.orphaned.values()) {
      if (matches(sub, event)) for (const prop of event.only.length ? event.only : sub.only) props.add(prop);
    }
    for (const [id, sub] of matching) {
      if (this.subscribers.has(id)) sub.onEvent?.(event);
    }
  }

  private reloadSubscriptions(
    subscriptions: Iterable<[symbol, RealtimeSubscription]> = this.subscribers,
    eventOnly: string[] = [],
  ) {
    const ids: symbol[] = [];
    for (const [id, sub] of subscriptions) {
      const only = eventOnly.length ? eventOnly : sub.only;
      if (!only.length) continue;
      const pending = this.pendingProps.get(id) ?? new Set<string>();
      for (const prop of only) pending.add(prop);
      this.pendingProps.set(id, pending);
      ids.push(id);
    }
    this.throttle?.queue(ids);
  }

  private resetBackoffIfStable() {
    if (this.openedAt !== undefined && performance.now() - this.openedAt >= MAX_RETRY_MS) {
      this.attempt = 0;
    }
  }

  private scheduleRetry() {
    this.resetBackoffIfStable();
    this.closeSource();
    this.cancelDebounce();
    const base = Math.min(MAX_RETRY_MS, 1000 * 2 ** this.attempt);
    this.attempt += 1;
    const delay = base * (0.5 + (this.options.random ?? Math.random)());
    this.retry = setTimeout(() => {
      this.retry = undefined;
      if (this.hasSubscribers) this.connect();
    }, delay);
    this.setStatus('closed');
  }

  private closeSource() {
    const source = this.source;
    this.source = undefined;
    this.connectedUrl = undefined;
    this.currentStreamId = null;
    this.openedAt = undefined;
    source?.close();
  }

  private stop() {
    clearTimeout(this.idle);
    this.idle = undefined;
    this.orphaned.clear();
    this.cancelDebounce();
    clearTimeout(this.retry);
    this.retry = undefined;
    this.closeSource();
    this.throttle?.dispose();
    this.throttle = undefined;
    this.pendingProps.clear();
    this.attempt = 0;
    this.hasHello = false;
    this.setStatus('closed');
  }

  private cancelDebounce() {
    clearTimeout(this.debounce);
    this.debounce = undefined;
    this.pendingUrl = undefined;
  }
}
