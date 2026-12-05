/** The inbox list state: the page's first page, the tab, and further pages by cursor. */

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
  more: () => void;
  patch: (change: (item: NotificationItem) => NotificationItem) => void;
}

export function useInboxList(initial: NotificationsPage): InboxList {
  const [page, setPage] = useState(initial);
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  // The latest request wins: a slow answer for a tab the user has left is dropped.
  const latest = useRef(0);

  // A live reload hands over a fresh first page; it replaces what the "All" tab holds.
  useEffect(() => {
    if (!unreadOnly) setPage(initial);
  }, [initial, unreadOnly]);

  const fetchPage = useCallback(async (only: boolean, cursor: string | null) => {
    const ticket = ++latest.current;
    setLoading(true);
    setError(false);
    const result = await listNotifications(only, cursor);
    if (ticket !== latest.current) return null;
    setLoading(false);
    if (!result.ok) {
      setError(true);
      return null;
    }
    return result.data;
  }, []);

  const choose = useCallback(
    async (only: boolean) => {
      setUnreadOnly(only);
      if (!only) {
        latest.current++; // drop an unread-tab request still in flight
        setLoading(false);
        return setPage(initial);
      }
      const data = await fetchPage(true, null);
      if (data) setPage(data);
    },
    [fetchPage, initial],
  );

  const more = useCallback(async () => {
    const data = await fetchPage(unreadOnly, page.next_cursor);
    if (data)
      setPage((prev) => ({ items: [...prev.items, ...data.items], next_cursor: data.next_cursor }));
  }, [fetchPage, unreadOnly, page.next_cursor]);

  const patch = useCallback(
    (change: (item: NotificationItem) => NotificationItem) =>
      setPage((prev) => ({ ...prev, items: prev.items.map(change) })),
    [],
  );

  return {
    items: page.items,
    cursor: page.next_cursor,
    unreadOnly,
    loading,
    error,
    choose: (only) => void choose(only),
    more: () => void more(),
    patch,
  };
}
