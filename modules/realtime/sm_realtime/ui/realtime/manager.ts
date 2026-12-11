import { readData, readInvalidation } from './events';
import { type ClosedProbeResult, type PauseReason, StreamErrorProbe } from './probe';
import { ReloadQueue } from './reloadQueue';
import { REMOUNT_GRACE_MS } from './remount';
import { RetryBackoff } from './retry';
import { buildStreamUrl } from './topics';
import type { RealtimeManagerOptions, RealtimeStatus, RealtimeSubscription } from './types';

export type { InvalidateEvent } from './events';
export type { RealtimeManagerOptions, RealtimeStatus, RealtimeSubscription } from './types';

export class RealtimeManager {
  private readonly subscribers = new Map<symbol, RealtimeSubscription>();
  private readonly listeners = new Set<(status: RealtimeStatus) => void>();
  private readonly reloads: ReloadQueue;
  private readonly retry: RetryBackoff;
  private readonly errorProbe: StreamErrorProbe;
  private idle?: ReturnType<typeof setTimeout>;
  private source?: EventSource;
  private connectedUrl?: string;
  private pendingUrl?: string;
  private debounce?: ReturnType<typeof setTimeout>;
  private openedAt?: number;
  private hasHello = false;
  // Reload subscribed props on the first hello if a connection attempt failed.
  private failedBeforeHello = false;
  private currentStatus: RealtimeStatus = 'idle';
  private currentStreamId: string | null = null;
  private paused: { reason: PauseReason; url: string } | null = null;
  private retryWaitingForProbe = false;

  constructor(private readonly options: RealtimeManagerOptions) {
    this.reloads = new ReloadQueue(options.throttleMs, options.reload);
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
    this.clearPause();
    const id = Symbol();
    this.subscribers.set(id, subscription);
    this.reloads.onSubscribe(id, subscription, options?.resync);
    this.updateTopics();
    return () => {
      if (!this.subscribers.delete(id)) return;
      this.reloads.onUnsubscribe(id, subscription);
      this.updateTopics();
    };
  }

  onStatus(callback: (status: RealtimeStatus) => void): () => void {
    this.listeners.add(callback);
    return () => this.listeners.delete(callback);
  }

  /** Reload all active subscriptions through the throttle (e.g. after history restore). */
  resync(): void {
    this.reloads.resync(this.subscribers);
  }

  /** Resume reconnecting after an auth or empty-topic pause (e.g. on next page visit). */
  resume(): void {
    const shouldResume = this.paused !== null || this.retryWaitingForProbe;
    this.clearPause();
    if (!shouldResume) return;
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
    const url = this.streamUrl();
    if (this.errorProbe.pending && this.errorProbe.url !== url) {
      this.errorProbe.cancel();
      if (this.retryWaitingForProbe) {
        this.retryWaitingForProbe = false;
        this.connect();
        return;
      }
    }
    if (this.paused?.reason === 'empty' && this.paused.url !== url) {
      this.paused = null;
    }
    if (this.retry.pending || this.retryWaitingForProbe) return;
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
    this.retryWaitingForProbe = false;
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
      if (shouldReload) this.reloads.reloadAll(this.subscribers);
    });
    source.addEventListener('invalidate', (event) => {
      if (source !== this.source) return;
      const invalidation = readInvalidation(event);
      if (invalidation) this.reloads.invalidate(this.subscribers, invalidation);
    });
    source.addEventListener('resync', () => {
      if (source === this.source) this.reloads.reloadAll(this.subscribers);
    });
    source.addEventListener('bye', () => {
      if (source === this.source) this.scheduleRetry();
    });
    source.onerror = () => {
      if (source !== this.source) return;
      this.currentStreamId = null;
      if (source.readyState === Source.CLOSED) {
        this.scheduleRetry();
        this.errorProbe.run(url, (result) => this.handleProbeResult(url, result));
      } else {
        this.failedBeforeHello ||= !this.hasHello;
        this.retry.resetIfStable(this.openedAt);
        this.openedAt = undefined;
        this.setStatus('connecting');
      }
    };
  }

  private handleProbeResult(url: string, result: ClosedProbeResult) {
    const shouldRetry = this.retryWaitingForProbe;
    this.retryWaitingForProbe = false;
    if (result === 'retry' || (result === 'empty' && url !== this.streamUrl())) {
      if (shouldRetry && this.hasSubscribers) this.connect();
      return;
    }
    this.retry.reset();
    this.paused = { reason: result, url };
    this.setStatus('closed');
  }

  private scheduleRetry() {
    this.failedBeforeHello ||= !this.hasHello;
    this.retry.resetIfStable(this.openedAt);
    this.closeSource();
    this.cancelDebounce();
    this.retryWaitingForProbe = false;
    this.retry.schedule(() => {
      if (!this.hasSubscribers) return;
      if (this.errorProbe.pending) {
        this.retryWaitingForProbe = true;
        return;
      }
      this.connect();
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

  private clearPause() {
    this.errorProbe.cancel();
    this.retryWaitingForProbe = false;
    this.paused = null;
  }

  private stop() {
    this.clearPause();
    clearTimeout(this.idle);
    this.idle = undefined;
    this.cancelDebounce();
    this.retry.reset();
    this.closeSource();
    this.reloads.dispose();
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
