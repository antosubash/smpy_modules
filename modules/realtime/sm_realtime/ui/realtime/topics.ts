import type { RealtimeSubscription } from './manager';
import { topicOf } from './remount';

// Match the server's query parser so unusable topics cannot fill the URL.
const MAX_TOPICS = 32;
const CHANNEL = /^[a-z][a-z0-9_.-]{0,63}$/;
const KEY = /^[A-Za-z0-9_.:-]{1,128}$/;

export function buildStreamUrl(
  baseUrl: string,
  subscriptions: Iterable<RealtimeSubscription>,
): string | null {
  const topics = new Set<string>();
  for (const sub of subscriptions) {
    if (!CHANNEL.test(sub.channel) || (sub.key !== undefined && !KEY.test(sub.key))) continue;
    topics.add(topicOf(sub));
  }
  if (topics.size === 0) return null;
  const query = [...topics]
    .sort()
    .slice(0, MAX_TOPICS)
    .map((topic) => `c=${encodeURIComponent(topic).replaceAll('%3A', ':')}`)
    .join('&');
  return `${baseUrl}${baseUrl.includes('?') ? '&' : '?'}${query}`;
}
