/** The inbox list with its tabs, bulk action and "Load more". */

import { Button } from '@simple-module-py/ui/components/ui/button';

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
  const tabs = [
    { unread: false, label: t(copy.tab_all) },
    { unread: true, label: t(copy.tab_unread) },
  ];
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex gap-1" role="tablist">
          {tabs.map((tab) => (
            <Button
              key={tab.label}
              type="button"
              role="tab"
              aria-selected={list.unreadOnly === tab.unread}
              variant={list.unreadOnly === tab.unread ? 'secondary' : 'ghost'}
              size="sm"
              onClick={() => list.choose(tab.unread)}
            >
              {tab.label}
            </Button>
          ))}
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
