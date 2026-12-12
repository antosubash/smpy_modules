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
  const failedRequest = useRef<
    | { kind: 'page'; only: boolean; cursor: string | null }
    | { kind: 'refresh'; only: boolean; count: number }
    | null
  >(null);
  const loadedPages = useRef(1);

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
      failedRequest.current = { kind: 'page', only, cursor };
      setError(true);
      return null;
    }
    return result.data;
  }, []);

  const fetchPages = useCallback(async (only: boolean, count: number) => {
    const ticket = ++latest.current;
    failedRequest.current = null;
    setLoading(true);
    setError(false);
    const items: NotificationItem[] = [];
    let cursor: string | null = null;
    for (let i = 0; i < count; i += 1) {
      const result = await listNotifications(only, cursor);
      if (ticket !== latest.current) return null;
      if (!result.ok) {
        setLoading(false);
        failedRequest.current = { kind: 'refresh', only, count };
        setError(true);
        return null;
      }
      items.push(...result.data.items);
      cursor = result.data.next_cursor;
      if (cursor === null) break;
    }
    setLoading(false);
    return { items, next_cursor: cursor };
  }, []);

  // A live reload hands over a fresh first page for All. When further pages are already
  // loaded and overlap, stitch the older tail underneath; otherwise reset to the fresh
  // page. On Unread, revalidate the loaded page depth from the server so items marked
  // read elsewhere cannot linger in a cached tail.
  useEffect(() => {
    if (!onUnread.current) {
      setPage((prev) => mergeFirstPage(prev, initial));
      return;
    }
    void fetchPages(true, loadedPages.current).then((data) => {
      if (data) setPage(data);
    });
  }, [initial, fetchPages]);

  const choose = useCallback(
    async (only: boolean) => {
      if (only === onUnread.current) return;
      onUnread.current = only;
      loadedPages.current = 1;
      setUnreadOnly(only);
      setPage(EMPTY_PAGE);
      const data = await fetchPage(only, null);
      if (data) setPage(data);
    },
    [fetchPage, setUnreadOnly],
  );

  const retry = useCallback(async () => {
    const target = failedRequest.current ?? { kind: 'page', only: onUnread.current, cursor: null };
    if (target.kind === 'refresh') {
      const data = await fetchPages(target.only, target.count);
      if (data) setPage(data);
      return;
    }
    const data = await fetchPage(target.only, target.cursor);
    if (!data) return;
    if (target.cursor) {
      loadedPages.current += 1;
      setPage((prev) => ({ items: [...prev.items, ...data.items], next_cursor: data.next_cursor }));
    } else {
      loadedPages.current = 1;
      setPage(data);
    }
  }, [fetchPage, fetchPages]);

  const more = useCallback(async () => {
    const data = await fetchPage(unreadOnly, page.next_cursor);
    if (data) {
      loadedPages.current += 1;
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
        loadedPages.current = 1;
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
