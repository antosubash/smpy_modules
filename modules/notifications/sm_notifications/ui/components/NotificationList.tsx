/** The inbox list with its tabs, bulk action and "Load more". */

import { Button } from '@simple-module-py/ui/components/ui/button';
import { type KeyboardEvent, useRef } from 'react';

import type { InboxList } from '../hooks/useInboxList';
import { keys, useT } from '../utils/i18n';
import type { NotificationItem as Item } from '../utils/types';
import { NotificationItem } from './NotificationItem';

interface Props {
  list: InboxList;
  onOpen: (item: Item) => void;
  onMarkAll: () => void;
  unread: number;
  markingAll: boolean;
}

export function NotificationList({ list, onOpen, onMarkAll, unread, markingAll }: Props) {
  const { t } = useT();
  const copy = keys.notifications.inbox;
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const tabs = [
    { unread: false, label: t(copy.tab_all) },
    { unread: true, label: t(copy.tab_unread) },
  ];

  function onTabKeyDown(index: number, event: KeyboardEvent<HTMLButtonElement>) {
    let next: number | null = null;
    if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
    else if (event.key === 'ArrowLeft') next = (index - 1 + tabs.length) % tabs.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = tabs.length - 1;
    if (next === null) return;
    event.preventDefault();
    tabRefs.current[next]?.focus();
    const target = tabs[next];
    if (target) list.choose(target.unread);
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex gap-1" role="tablist">
          {tabs.map((tab, index) => {
            const selected = list.unreadOnly === tab.unread;
            return (
              <Button
                key={tab.label}
                ref={(node) => {
                  tabRefs.current[index] = node;
                }}
                type="button"
                role="tab"
                tabIndex={selected ? 0 : -1}
                aria-selected={selected}
                variant={selected ? 'secondary' : 'ghost'}
                size="sm"
                onClick={() => list.choose(tab.unread)}
                onKeyDown={(event) => onTabKeyDown(index, event)}
              >
                {tab.label}
              </Button>
            );
          })}
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={markingAll || unread === 0}
          aria-busy={markingAll}
          onClick={onMarkAll}
        >
          {t(copy.mark_all_read)}
        </Button>
      </div>
      {list.error && (
        <p role="alert" className="text-sm text-destructive">
          {t(copy.load_failed)}
        </p>
      )}
      {list.items.length === 0 && !list.loading ? (
        <p className="py-8 text-center text-sm text-muted-foreground">
          {t(list.unreadOnly ? copy.empty_unread : copy.empty)}
        </p>
      ) : (
        <ul className="space-y-2">
          {list.items.map((item) => (
            <NotificationItem key={item.id} item={item} onOpen={onOpen} />
          ))}
        </ul>
      )}
      {list.cursor && (
        <Button type="button" variant="outline" disabled={list.loading} onClick={list.more}>
          {t(copy.load_more)}
        </Button>
      )}
    </div>
  );
}
