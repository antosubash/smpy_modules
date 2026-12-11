/** One inbox row: title, body, relative time, an unread dot. Text only, never HTML. */

import { activeLocale } from '@simple-module-py/i18n';
import type { MouseEvent } from 'react';

import { keys, useT } from '../utils/i18n';
import type { NotificationItem as Item } from '../utils/types';

const ROW_CLASS = 'flex w-full items-start gap-3 rounded-md border p-3 text-left hover:bg-accent';

function isModifiedClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey;
}

const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ['day', 86_400],
  ['hour', 3_600],
  ['minute', 60],
];

function relativeTime(iso: string, now = Date.now()): string {
  const seconds = Math.round((Date.parse(iso) - now) / 1000);
  const formatter = new Intl.RelativeTimeFormat(activeLocale(), {
    numeric: 'auto',
  });
  for (const [unit, size] of UNITS) {
    if (Math.abs(seconds) >= size) return formatter.format(Math.trunc(seconds / size), unit);
  }
  return formatter.format(seconds, 'second');
}

export function NotificationItem({ item, onOpen }: { item: Item; onOpen: (item: Item) => void }) {
  const { t } = useT();
  const unread = item.read_at === null;
  const content = (
    <>
      <span
        aria-hidden="true"
        className={`mt-1.5 size-2 shrink-0 rounded-full ${unread ? 'bg-primary' : 'bg-transparent'}`}
      />
      {unread && <span className="sr-only">{t(keys.notifications.inbox.unread_dot)}</span>}
      <span className="min-w-0 flex-1">
        <span className={`block text-sm ${unread ? 'font-semibold' : 'font-medium'}`}>
          {item.title}
        </span>
        {item.body && (
          <span className="block whitespace-pre-line text-sm text-muted-foreground">
            {item.body}
          </span>
        )}
      </span>
      <time dateTime={item.created_at} className="shrink-0 text-xs text-muted-foreground">
        {relativeTime(item.created_at)}
      </time>
    </>
  );

  function onAnchorClick(event: MouseEvent<HTMLAnchorElement>) {
    if (event.defaultPrevented || isModifiedClick(event)) return;
    event.preventDefault();
    onOpen(item);
  }

  return (
    <li>
      {item.link ? (
        <a
          href={item.link}
          data-item={item.id}
          data-unread={unread}
          onClick={onAnchorClick}
          className={ROW_CLASS}
        >
          {content}
        </a>
      ) : (
        <button
          type="button"
          data-item={item.id}
          data-unread={unread}
          onClick={() => onOpen(item)}
          className={ROW_CLASS}
        >
          {content}
        </button>
      )}
    </li>
  );
}
