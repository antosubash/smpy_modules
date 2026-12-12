/** Shapes of the notifications API and the Inertia pages (see `inbox/queries.py`). */

export interface NotificationItem {
  id: string;
  kind: string;
  title: string;
  /** Plain text; `null` when the notification has none. */
  body: string | null;
  /** Validated server-side: a relative path or an absolute URL on the site's own origin. */
  link: string | null;
  created_at: string;
  read_at: string | null;
}

export interface NotificationsPage {
  items: NotificationItem[];
  next_cursor: string | null;
}

export interface InboxProps {
  notifications: NotificationsPage;
  unread: number;
  user_id: string;
}

export type EmailMode = 'immediate' | 'daily' | 'off';
export type Channel = 'in_app' | 'email' | 'push';

export interface KindPreference {
  key: string;
  label_key: string;
  label?: string;
  module: string;
  channels: Record<Channel, boolean>;
}

export interface Preferences {
  email_mode: EmailMode;
  email_available: boolean;
  push_available: boolean;
  vapid_public_key: string;
  kinds: KindPreference[];
}

export interface PushConfig {
  push_available: boolean;
  vapid_public_key: string;
  subscriptions_count: number;
}

export interface PushSubscribeBody {
  endpoint: string;
  keys: {
    p256dh: string;
    auth: string;
  };
}

/** What a PUT sends: the read-only fields of a GET are left out. */
export interface PreferencesBody {
  email_mode: EmailMode;
  kinds: { key: string; channels: Record<Channel, boolean> }[];
}

export const DELIVERY_STATUSES = ['pending', 'digest', 'sent', 'failed', 'skipped'] as const;
export type DeliveryStatus = (typeof DELIVERY_STATUSES)[number];

export type DeliveryStatusCounts = Record<DeliveryStatus, number>;

export interface SkippedReasonCount {
  reason: string;
  count: number;
}

export interface FailedDelivery {
  id: string;
  kind: string | null;
  channel: string;
  error_code: string;
  attempts: number;
  failed_at: string;
}

export interface DeliveriesProps {
  counts: DeliveryStatusCounts;
  skipped_reasons: SkippedReasonCount[];
  recent_failures: FailedDelivery[];
  can_retry: boolean;
}
