import type { InvalidateEvent } from './events';
import type { RealtimeSubscription } from './manager';

// A same-page Inertia visit remounts the page: its subscriptions end and
// start again. Keep the stream and their pending reloads across that gap.
export const REMOUNT_GRACE_MS = 1000;

export const topicOf = ({ channel, key }: RealtimeSubscription) =>
  key === undefined ? channel : `${channel}:${key}`;

export const matches = ({ channel, key }: RealtimeSubscription, event: InvalidateEvent) =>
  channel === event.channel && (key === undefined || key === event.key);

// A remount brings back the same topic with the same props.
const remountKey = (sub: RealtimeSubscription) => `${topicOf(sub)} ${[...sub.only].sort()}`;

type Orphan = { sub: RealtimeSubscription; props: Set<string>; at: number };

/** Recently ended subscriptions and the reloads they still owe. */
export class RemountCarry {
  private readonly orphans = new Map<string, Orphan>();

  /** A subscription ended with these props still pending. */
  end(sub: RealtimeSubscription, pending: Iterable<string>): void {
    this.prune();
    const key = remountKey(sub);
    const orphan = this.orphans.get(key) ?? { sub, props: new Set<string>(), at: 0 };
    for (const prop of pending) orphan.props.add(prop);
    orphan.at = performance.now();
    this.orphans.set(key, orphan);
  }

  /** The props owed to a new subscription that remounts an ended one. */
  take(sub: RealtimeSubscription): string[] {
    this.prune();
    const key = remountKey(sub);
    const orphan = this.orphans.get(key);
    this.orphans.delete(key);
    return orphan ? [...orphan.props] : [];
  }

  /** An invalidation arrived: ended subscriptions it matches owe a reload. */
  owe(event: InvalidateEvent): void {
    this.prune();
    for (const { sub, props } of this.orphans.values()) {
      if (!matches(sub, event)) continue;
      for (const prop of event.only.length ? event.only : sub.only) props.add(prop);
    }
  }

  /** The stream recovered or resynced: every ended subscription owes its props. */
  oweAll(): void {
    this.prune();
    for (const { sub, props } of this.orphans.values()) {
      for (const prop of sub.only) props.add(prop);
    }
  }

  clear(): void {
    this.orphans.clear();
  }

  private prune() {
    const now = performance.now();
    for (const [key, { at }] of this.orphans) {
      if (now - at > REMOUNT_GRACE_MS) this.orphans.delete(key);
    }
  }
}
