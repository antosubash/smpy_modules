/** The inbox list state: the page's first page, the tab, and further pages by cursor. */

import { useRemember } from '@inertiajs/react';
import { useCallback, useEffect, useRef, useState } from 'react';

import { listNotifications } from '../utils/api';
import type { NotificationItem, NotificationsPage } from '../utils/types';

export interface InboxList {
  items: NotificationItem[];
  cursor: string | null;
  unreadOnly: boolean;
  loading: boolean;
  error: boolean;
  choose: (unreadOnly: boolean) => void;
  retry: () => void;
  more: () => void;
  patch: (change: (item: NotificationItem) => NotificationItem) => void;
  markAllRead: (stamp: string) => void;
}

const EMPTY_PAGE: NotificationsPage = { items: [], next_cursor: null };

function mergeFirstPage(prev: NotificationsPage, fresh: NotificationsPage): NotificationsPage {
  if (prev.items.length === 0 || fresh.items.length === 0 || fresh.next_cursor === null) {
    return fresh;
  }
  const lastFreshId = fresh.items[fresh.items.length - 1].id;
  const overlapIndex = prev.items.findIndex((item) => item.id === lastFreshId);
  // Only stitch cached tail pages when the refreshed first page overlaps inside `prev`
  // with strictly older items remaining; otherwise reset to the authoritative fresh page.
  if (overlapIndex === -1 || overlapIndex >= prev.items.length - 1) return fresh;
  const freshIds = new Set(fresh.items.map((item) => item.id));
  const tail = prev.items.slice(overlapIndex + 1).filter((item) => !freshIds.has(item.id));
  if (tail.length === 0) return fresh;
  return {
    items: [...fresh.items, ...tail],
    next_cursor: prev.next_cursor,
  };
}

export function useInboxList(initial: NotificationsPage): InboxList {
  const [unreadOnly, setUnreadOnly] = useRemember(false, 'notifications:inbox:unread');
  const [page, setPage] = useState<NotificationsPage>(() => (unreadOnly ? EMPTY_PAGE : initial));
  const [loading, setLoading] = useState(unreadOnly);
  const [error, setError] = useState(false);
  // The latest request wins: a slow answer for a tab the user has left is dropped.
  const latest = useRef(0);
  const failedRequest = useRef<{ only: boolean; cursor: string | null } | null>(null);

  const onUnread = useRef(unreadOnly);
  onUnread.current = unreadOnly;

  const fetchPage = useCallback(async (only: boolean, cursor: string | null) => {
    const ticket = ++latest.current;
    failedRequest.current = null;
    setLoading(true);
    setError(false);
    const result = await listNotifications(only, cursor);
    if (ticket !== latest.current) return null;
    setLoading(false);
    if (!result.ok) {
      failedRequest.current = { only, cursor };
      setError(true);
      return null;
    }
    return result.data;
  }, []);

  // A live reload hands over a fresh first page. When further pages are already loaded
  // and overlap with the fresh first page, stitch the older tail underneath so scrolled
  // history stays intact; otherwise replace with the authoritative fresh first page.
  useEffect(() => {
    if (!onUnread.current) {
      setPage((prev) => mergeFirstPage(prev, initial));
      return;
    }
    void fetchPage(true, null).then((data) => {
      if (data) setPage((prev) => mergeFirstPage(prev, data));
    });
  }, [initial, fetchPage]);

  const choose = useCallback(
    async (only: boolean) => {
      if (only === onUnread.current) return;
      onUnread.current = only;
      setUnreadOnly(only);
      const data = await fetchPage(only, null);
      if (data) setPage(data);
    },
    [fetchPage, setUnreadOnly],
  );

  const retry = useCallback(async () => {
    const target = failedRequest.current ?? { only: onUnread.current, cursor: null };
    const data = await fetchPage(target.only, target.cursor);
    if (!data) return;
    if (target.cursor) {
      setPage((prev) => ({ items: [...prev.items, ...data.items], next_cursor: data.next_cursor }));
    } else {
      setPage(data);
    }
  }, [fetchPage]);

  const more = useCallback(async () => {
    const data = await fetchPage(unreadOnly, page.next_cursor);
    if (data) {
      setPage((prev) => ({ items: [...prev.items, ...data.items], next_cursor: data.next_cursor }));
    }
  }, [fetchPage, unreadOnly, page.next_cursor]);

  const patch = useCallback(
    (change: (item: NotificationItem) => NotificationItem) =>
      setPage((prev) => ({ ...prev, items: prev.items.map(change) })),
    [],
  );

  const markAllRead = useCallback(
    (stamp: string) => {
      if (onUnread.current) {
        setPage(EMPTY_PAGE);
        void fetchPage(true, null).then((data) => {
          if (data) setPage(data);
        });
        return;
      }
      setPage((prev) => ({
        ...prev,
        items: prev.items.map((row) => (row.read_at === null ? { ...row, read_at: stamp } : row)),
      }));
    },
    [fetchPage],
  );

  return {
    items: page.items,
    cursor: page.next_cursor,
    unreadOnly,
    loading,
    error,
    choose: (only) => void choose(only),
    retry: () => void retry(),
    more: () => void more(),
    patch,
    markAllRead,
  };
}
