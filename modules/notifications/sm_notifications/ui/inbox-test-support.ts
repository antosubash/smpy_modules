/** Shared Inbox test fixtures and teardown helper. */

import { updateI18n } from '@simple-module-py/i18n';
import { vi } from 'vitest';

import { clearRemembered } from './page-test-support';
import type { InboxProps, NotificationItem } from './utils/types';

export const note = (id: string, extra: Partial<NotificationItem> = {}): NotificationItem => ({
  id,
  kind: 'demo.thing',
  title: `Title ${id}`,
  body: `Body ${id}`,
  link: null,
  created_at: new Date().toISOString(),
  read_at: null,
  ...extra,
});

export function inboxProps(extra: Partial<InboxProps> = {}): InboxProps {
  return {
    notifications: { items: [note('a', { link: '/orders/1' }), note('b')], next_cursor: null },
    unread: 2,
    user_id: 'u-1',
    ...extra,
  };
}

export function resetInboxTest(): void {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  clearRemembered();
  updateI18n({ locale: 'en', messages: {} });
  document.body.innerHTML = '';
}
