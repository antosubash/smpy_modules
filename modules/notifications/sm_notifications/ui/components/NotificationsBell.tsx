/**
 * A bell linking to the inbox, with the unread count (`99+` at the cap). The host mounts it
 * where it likes: the framework's topbar has no actions slot (simple_module_python#1395).
 */

import { Link, usePage } from '@inertiajs/react';
import { Bell } from 'lucide-react';

import { useNotificationsLive } from '../hooks/useNotificationsLive';
import { INBOX_URL } from '../utils/api';
import { keys, useT } from '../utils/i18n';

/** The server counts up to this many, so a count at the cap means "at least". */
export const UNREAD_CAP = 99;

interface BellProps {
  auth?: { user?: { id?: unknown } | null };
  /** The shared prop; on the inbox page the page's own list takes this name. */
  notifications?: { unread?: unknown };
  unread?: unknown;
}

function countFrom(props: BellProps): number {
  const shared = props.notifications?.unread;
  if (typeof shared === 'number') return shared;
  return typeof props.unread === 'number' ? props.unread : 0;
}

function LiveBell({ userId, count }: { userId: string; count: number }) {
  const { t } = useT();
  useNotificationsLive(userId);
  const copy = keys.notifications.bell;
  const label = count > 0 ? t(copy.label_unread, { count }) : t(copy.label);
  return (
    <Link
      href={INBOX_URL}
      aria-label={label}
      title={t(copy.label)}
      className="relative inline-flex size-9 items-center justify-center rounded-md hover:bg-accent"
    >
      <Bell className="size-5" aria-hidden="true" />
      {count > 0 && (
        <span className="absolute -right-0.5 -top-0.5 min-w-4 rounded-full bg-destructive px-1 text-center text-[10px] font-semibold leading-4 text-destructive-foreground">
          {count >= UNREAD_CAP ? `${UNREAD_CAP}+` : count}
        </span>
      )}
    </Link>
  );
}

export function NotificationsBell() {
  const props = usePage().props as BellProps;
  const id = props.auth?.user?.id;
  if (id === undefined || id === null) return null;
  return <LiveBell userId={String(id)} count={countFrom(props)} />;
}
