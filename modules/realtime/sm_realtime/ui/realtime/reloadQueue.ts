import type { InvalidateEvent } from './events';
import { matches, RemountCarry } from './remount';
import { createThrottle } from './throttle';
import type { RealtimeSubscription } from './types';

export class ReloadQueue {
  private readonly pendingProps = new Map<symbol, Set<string>>();
  private readonly carry = new RemountCarry();
  private throttle?: ReturnType<typeof createThrottle<symbol>>;

  constructor(
    private readonly throttleMs: number,
    private readonly reload: (only: string[]) => void,
  ) {}

  onSubscribe(id: symbol, subscription: RealtimeSubscription, resync?: boolean): void {
    this.throttle ??= createThrottle<symbol>(
      this.throttleMs,
      (ids) => {
        const only = new Set<string>();
        for (const subId of ids) {
          for (const prop of this.pendingProps.get(subId) ?? []) only.add(prop);
          this.pendingProps.delete(subId);
        }
        if (only.size) this.reload([...only]);
      },
      () => globalThis.document?.hidden ?? false,
    );
    const carried = this.carry.take(subscription);
    if (resync) {
      this.queue(
        [[id, subscription]],
        carried.length ? [...carried, ...subscription.only] : subscription.only,
      );
    } else if (carried.length) {
      this.queue([[id, subscription]], carried);
    }
  }

  onUnsubscribe(id: symbol, subscription: RealtimeSubscription): void {
    this.carry.end(subscription, this.pendingProps.get(id) ?? []);
    this.pendingProps.delete(id);
    this.throttle?.discard(id);
  }

  resync(subscribers: Iterable<[symbol, RealtimeSubscription]>): void {
    this.queue(subscribers);
  }

  reloadAll(subscribers: Iterable<[symbol, RealtimeSubscription]>): void {
    this.queue(subscribers);
    // A page mid-remount owes the same catch-up to its next subscription.
    this.carry.oweAll();
  }

  invalidate(subscribers: Map<symbol, RealtimeSubscription>, event: InvalidateEvent): void {
    const matching = [...subscribers].filter(([, sub]) => matches(sub, event));
    this.queue(matching, event.only);
    // A page mid-remount still owes this reload to its next subscription.
    this.carry.owe(event);
    for (const [id, sub] of matching) {
      if (subscribers.has(id)) sub.onEvent?.(event);
    }
  }

  dispose(): void {
    this.carry.clear();
    this.throttle?.dispose();
    this.throttle = undefined;
    this.pendingProps.clear();
  }

  private queue(
    subscriptions: Iterable<[symbol, RealtimeSubscription]>,
    eventOnly: string[] = [],
  ): void {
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
}
