/** The notifications JSON API. `apiFetch` adds the session CSRF token to writes. */

import { type ApiResult, apiFetch } from '@simple-module-py/ui/lib/api';

import type { NotificationsPage, Preferences, PreferencesBody } from './types';

const API_BASE = '/api/notifications';
export const INBOX_URL = '/notifications';
export const PREFERENCES_URL = '/notifications/preferences';
export const ADMIN_DELIVERIES_URL = '/admin/notifications/deliveries';

export function listNotifications(
  unreadOnly: boolean,
  cursor?: string | null,
): Promise<ApiResult<NotificationsPage>> {
  const query = new URLSearchParams();
  if (unreadOnly) query.set('unread', 'true');
  if (cursor) query.set('cursor', cursor);
  const qs = query.toString();
  return apiFetch<NotificationsPage>(qs ? `${API_BASE}?${qs}` : API_BASE);
}

export function markRead(id: string): Promise<ApiResult<null>> {
  return apiFetch<null>(`${API_BASE}/${encodeURIComponent(id)}/read`, { method: 'POST' });
}

export function markAllRead(): Promise<ApiResult<{ updated: number }>> {
  return apiFetch<{ updated: number }>(`${API_BASE}/read-all`, { method: 'POST' });
}

export function getPreferences(): Promise<ApiResult<Preferences>> {
  return apiFetch<Preferences>(`${API_BASE}/preferences`);
}

export function savePreferences(body: PreferencesBody): Promise<ApiResult<Preferences>> {
  return apiFetch<Preferences>(`${API_BASE}/preferences`, { method: 'PUT', json: body });
}

export function retryDelivery(id: string): Promise<ApiResult<{ id: string; status: string }>> {
  return apiFetch<{ id: string; status: string }>(
    `${API_BASE}/admin/deliveries/${encodeURIComponent(id)}/retry`,
    { method: 'POST' },
  );
}
