/** Mark one or all notifications read, then refresh the unread count the page shows. */

import { router } from '@inertiajs/react';
import { useRef, useState } from 'react';

import { markAllRead, markRead } from '../utils/api';
import type { NotificationItem } from '../utils/types';

const COUNT_PROP = ['unread'];
/** The props that make up the page's cached copy in browser history. */
const PAGE_PROPS = ['unread', 'notifications'];
const REFRESH_TIMEOUT_MS = 2000;

/** Refresh the page props and wait, so the history entry holds them before we navigate away. */
function refresh(only: string[]): Promise<void> {
  const reloaded = new Promise<void>((resolve) =>
    router.reload({ only, onFinish: () => resolve() }),
  );
  // A hung reload must not hold the user on this page.
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<void>((resolve) => {
    timer = setTimeout(resolve, REFRESH_TIMEOUT_MS);
  });
  return Promise.race([reloaded, timeout]).finally(() => clearTimeout(timer));
}

/** Same origin: an in-app visit with the path; otherwise a full navigation (Inertia would error). */
function go(link: string): void {
  const url = new URL(link, window.location.href);
  if (url.origin === window.location.origin) router.visit(url.pathname + url.search + url.hash);
  else window.location.assign(url.href);
}

export function useMarkRead(patch: (change: (item: NotificationItem) => NotificationItem) => void) {
  const busy = useRef(false); // a second click in the same tick sees `markingAll` unchanged
  const opening = useRef(false);
  const [markingAll, setMarkingAll] = useState(false);
  const stamp = () => new Date().toISOString();

  async function open(item: NotificationItem): Promise<void> {
    if (opening.current) return;
    opening.current = true;
    try {
      await openItem(item);
    } finally {
      opening.current = false;
    }
  }

  async function openItem(item: NotificationItem): Promise<void> {
    if (item.read_at === null) {
      const result = await markRead(item.id);
      if (result.ok) {
        patch((row) => (row.id === item.id ? { ...row, read_at: stamp() } : row));
        // Back restores this page's cached props, so refresh them (read state included) first.
        if (item.link) await refresh(PAGE_PROPS);
        else router.reload({ only: COUNT_PROP });
      }
    }
    if (item.link) go(item.link);
  }

  async function all(): Promise<void> {
    if (busy.current) return;
    busy.current = true;
    setMarkingAll(true);
    const result = await markAllRead();
    busy.current = false;
    setMarkingAll(false);
    if (!result.ok) return;
    patch((row) => (row.read_at === null ? { ...row, read_at: stamp() } : row));
    router.reload({ only: COUNT_PROP });
  }

  return { open, all, markingAll };
}
