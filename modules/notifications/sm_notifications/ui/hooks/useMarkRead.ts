/** Mark one or all notifications read, then refresh the unread count the page shows. */

import { router } from '@inertiajs/react';

import { markAllRead, markRead } from '../utils/api';
import type { NotificationItem } from '../utils/types';

const COUNT_PROP = ['unread'];

/** Same origin: an in-app visit with the path; otherwise a full navigation (Inertia would error). */
export function go(link: string): void {
  const url = new URL(link, window.location.href);
  if (url.origin === window.location.origin) router.visit(url.pathname + url.search + url.hash);
  else window.location.assign(url.href);
}

export function useMarkRead(patch: (change: (item: NotificationItem) => NotificationItem) => void) {
  const stamp = () => new Date().toISOString();

  async function open(item: NotificationItem): Promise<void> {
    if (item.read_at === null) {
      const result = await markRead(item.id);
      if (result.ok) {
        patch((row) => (row.id === item.id ? { ...row, read_at: stamp() } : row));
        router.reload({ only: COUNT_PROP });
      }
    }
    if (item.link) go(item.link);
  }

  async function all(): Promise<void> {
    const result = await markAllRead();
    if (!result.ok) return;
    patch((row) => (row.read_at === null ? { ...row, read_at: stamp() } : row));
    router.reload({ only: COUNT_PROP });
  }

  return { open, all };
}
