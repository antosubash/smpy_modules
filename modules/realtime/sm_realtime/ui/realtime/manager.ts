import { type InvalidateEvent, readData, readInvalidation } from './events';
import { type PauseReason, StreamErrorProbe } from './probe';
import { matches, REMOUNT_GRACE_MS, RemountCarry } from './remount';
import { RetryBackoff } from './retry';
import { createThrottle } from './throttle';
import { buildStreamUrl } from './topics';
import type { RealtimeManagerOptions, RealtimeStatus, RealtimeSubscription } from './types';

export type { InvalidateEvent } from './events';
export type { RealtimeManagerOptions, RealtimeStatus, RealtimeSubscription } from './types';

export class RealtimeManager {
  private readonly subscribers = new Map<symbol, RealtimeSubscription>();
  private readonly pendingProps = new Map<symbol, Set<string>>();
  private readonly listeners = new Set<(status: RealtimeStatus) => void>();
  private readonly carry = new RemountCarry();
  private readonly retry: RetryBackoff;
  private readonly errorProbe: StreamErrorProbe;
  private idle?: ReturnType<typeof setTimeout>;
  private source?: EventSource;
  private connectedUrl?: string;
  private pendingUrl?: string;
  private debounce?: ReturnType<typeof setTimeout>;
  private throttle?: ReturnType<typeof createThrottle<symbol>>;
  private openedAt?: number;
  private hasHello = false;
  // Reload subscribed props on the first hello if a connection attempt failed.
  private failedBeforeHello = false;
  private currentStatus: RealtimeStatus = 'idle';
  private currentStreamId: string | null = null;
  private paused: PauseReason | null = null;

  constructor(private readonly options: RealtimeManagerOptions) {
    this.retry = new RetryBackoff(options.random);
    this.errorProbe = new StreamErrorProbe(options.probe);
  }

  get status(): RealtimeStatus {
    return this.currentStatus;
  }

  get streamId(): string | null {
    return this.currentStreamId;
  }

  get hasSubscribers(): boolean {
    return this.subscribers.size > 0;
  }

  subscribe(subscription: RealtimeSubscription, options?: { resync?: boolean }): () => void {
    clearTimeout(this.idle);
    this.idle = undefined;
    this.errorProbe.cancel();
    this.paused = null;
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
    const carried = this.carry.take(subscription);
    if (options?.resync) {
      this.reloadSubscriptions(
        [[id, subscription]],
        carried.length ? [...carried, ...subscription.only] : subscription.only,
      );
    } else if (carried.length) {
      this.reloadSubscriptions([[id, subscription]], carried);
    }
    this.updateTopics();
    return () => {
      if (!this.subscribers.delete(id)) return;
      this.carry.end(subscription, this.pendingProps.get(id) ?? []);
      this.pendingProps.delete(id);
      this.throttle?.discard(id);
      this.updateTopics();
    };
  }

  onStatus(callback: (status: RealtimeStatus) => void): () => void {
    this.listeners.add(callback);
    return () => this.listeners.delete(callback);
  }

  /** Reload all active subscriptions through the throttle (e.g. after history restore). */
  resync(): void {
    this.reloadSubscriptions();
  }

  /** Resume reconnecting after an auth or empty-topic pause (e.g. on next page visit). */
  resume(): void {
    this.errorProbe.cancel();
    if (this.paused === null) return;
    this.paused = null;
    this.retry.reset();
    this.updateTopics();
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
    return buildStreamUrl(this.options.url, this.subscribers.values());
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
    if (this.retry.pending) return;
    const url = this.streamUrl();
    if (url === null) {
      this.cancelDebounce();
      this.closeSource();
      this.setStatus('closed');
      return;
    }
    if (this.paused !== null) return;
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
    this.errorProbe.cancel();
    this.retry.resetIfStable(this.openedAt);
    this.closeSource();
    const Source = this.options.EventSourceImpl ?? globalThis.EventSource;
    const url = this.streamUrl();
    if (!Source || url === null) {
      this.setStatus('closed');
      return;
    }
    const source = new Source(url);
    this.source = source;
    this.connectedUrl = url;
    this.setStatus('connecting');

    source.addEventListener('hello', (event) => {
      if (source !== this.source) return;
      const data = readData(event);
      if (typeof data?.stream !== 'string') return;
      const shouldReload = this.hasHello || this.failedBeforeHello || data.reconnected === true;
      this.hasHello = true;
      this.failedBeforeHello = false;
      this.openedAt = performance.now();
      this.currentStreamId = data.stream;
      this.setStatus('open');
      if (shouldReload) this.reloadAll();
    });
    source.addEventListener('invalidate', (event) => {
      if (source !== this.source) return;
      const invalidation = readInvalidation(event);
      if (invalidation) this.invalidate(invalidation);
    });
    source.addEventListener('resync', () => {
      if (source === this.source) this.reloadAll();
    });
    source.addEventListener('bye', () => {
      if (source === this.source) this.scheduleRetry();
    });
    source.onerror = () => {
      if (source !== this.source) return;
      this.currentStreamId = null;
      if (source.readyState === Source.CLOSED) {
        this.scheduleRetry();
        this.errorProbe.run(url, (reason) => {
          this.retry.reset();
          this.paused = reason;
          this.setStatus('closed');
        });
      } else {
        this.failedBeforeHello ||= !this.hasHello;
        this.retry.resetIfStable(this.openedAt);
        this.openedAt = undefined;
        this.setStatus('connecting');
      }
    };
  }

  private reloadAll() {
    this.reloadSubscriptions();
    // A page mid-remount owes the same catch-up to its next subscription.
    this.carry.oweAll();
  }

  private invalidate(event: InvalidateEvent) {
    const matching = [...this.subscribers].filter(([, sub]) => matches(sub, event));
    this.reloadSubscriptions(matching, event.only);
    // A page mid-remount still owes this reload to its next subscription.
    this.carry.owe(event);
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

  private scheduleRetry() {
    this.failedBeforeHello ||= !this.hasHello;
    this.retry.resetIfStable(this.openedAt);
    this.closeSource();
    this.cancelDebounce();
    this.retry.schedule(() => {
      if (this.hasSubscribers) this.connect();
    });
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
    this.errorProbe.cancel();
    this.paused = null;
    clearTimeout(this.idle);
    this.idle = undefined;
    this.carry.clear();
    this.cancelDebounce();
    this.retry.reset();
    this.closeSource();
    this.throttle?.dispose();
    this.throttle = undefined;
    this.pendingProps.clear();
    this.hasHello = false;
    this.failedBeforeHello = false;
    this.setStatus('closed');
  }

  private cancelDebounce() {
    clearTimeout(this.debounce);
    this.debounce = undefined;
    this.pendingUrl = undefined;
  }
}
