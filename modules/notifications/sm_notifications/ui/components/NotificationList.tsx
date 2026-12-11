/** The inbox list with its tabs, bulk action and "Load more". */

import { Button } from '@simple-module-py/ui/components/ui/button';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@simple-module-py/ui/components/ui/tabs';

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

type TabValue = 'all' | 'unread';

export function NotificationList({ list, onOpen, onMarkAll, unread, markingAll }: Props) {
  const { t } = useT();
  const copy = keys.notifications.inbox;
  const activeTab: TabValue = list.unreadOnly ? 'unread' : 'all';

  const panelBody = (
    <div className="space-y-4">
      {list.error && (
        <div role="alert" className="flex items-center gap-3 text-sm text-destructive">
          <span>{t(copy.load_failed)}</span>
          <Button type="button" variant="outline" size="sm" onClick={list.retry}>
            {t(copy.retry)}
          </Button>
        </div>
      )}
      {list.items.length === 0 && !list.loading && !list.error ? (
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

  return (
    <Tabs
      value={activeTab}
      onValueChange={(value) => list.choose(value === 'unread')}
      className="gap-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <TabsList aria-label={t(keys.notifications.page.inbox_title)}>
          <TabsTrigger value="all">{t(copy.tab_all)}</TabsTrigger>
          <TabsTrigger value="unread">{t(copy.tab_unread)}</TabsTrigger>
        </TabsList>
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
      <TabsContent value="all">{activeTab === 'all' ? panelBody : null}</TabsContent>
      <TabsContent value="unread">{activeTab === 'unread' ? panelBody : null}</TabsContent>
    </Tabs>
  );
}
