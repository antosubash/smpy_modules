/** The signed-in user's notifications (`/notifications`, Inertia page `Notifications/Inbox`). */

import { Head, Link, router } from '@inertiajs/react';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';

import { NotificationList } from '../ui/components/NotificationList';
import { useInboxList } from '../ui/hooks/useInboxList';
import { useMarkRead } from '../ui/hooks/useMarkRead';
import { useNotificationsLive } from '../ui/hooks/useNotificationsLive';
import { PREFERENCES_URL } from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import type { InboxProps } from '../ui/utils/types';

function Inbox({ notifications, unread, user_id: userId }: InboxProps) {
  const { t } = useT();
  const list = useInboxList(notifications);
  const marks = useMarkRead(list.patch, list.markAllRead);
  // The notice reloads the list; the count lives in its own prop (the shared one is shadowed).
  useNotificationsLive(userId, () => router.reload({ only: ['unread'] }));
  const title = t(keys.notifications.page.inbox_title);
  return (
    <>
      <Head title={title} />
      <PageShell
        title={unread > 0 ? t(keys.notifications.inbox.heading_unread, { count: unread }) : title}
        description={t(keys.notifications.page.inbox_subtitle)}
        actions={
          <Link href={PREFERENCES_URL} className="text-sm underline">
            {t(keys.notifications.inbox.settings)}
          </Link>
        }
      >
        <NotificationList
          list={list}
          unread={unread}
          markingAll={marks.markingAll}
          onOpen={(item) => void marks.open(item)}
          onMarkAll={() => void marks.all()}
        />
      </PageShell>
    </>
  );
}

Inbox.layout = [AuthenticatedLayout];
export default Inbox;
