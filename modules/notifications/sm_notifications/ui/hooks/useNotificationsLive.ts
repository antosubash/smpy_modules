/** Follow the signed-in user's `notifications` realtime channel. */

import { useRealtime } from '@simple-module-py/realtime';

const CHANNEL = 'notifications';
/** The prop a notice reloads: the shared `notifications` prop, or the inbox page's list. */
const LIVE_ONLY = ['notifications'];

/** The server tells the user's open pages to reload `notifications`; `onNotice` is extra. */
export function useNotificationsLive(userId: string, onNotice?: () => void): void {
  useRealtime({ channel: CHANNEL, key: userId, only: LIVE_ONLY, onEvent: onNotice });
}
