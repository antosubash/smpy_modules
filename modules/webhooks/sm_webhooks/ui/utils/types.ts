/** TypeScript shapes for the webhooks admin console. */

export type DeliveryStatus = 'pending' | 'delivering' | 'delivered' | 'failed' | 'dead';

export interface EndpointItem {
  id: string;
  name: string;
  url: string;
  events: string[];
  enabled: boolean;
  consecutive_failures: number;
  disabled_reason: string | null;
  has_previous_secret: boolean;
  previous_secret_expires_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface EndpointCreatedResponse extends EndpointItem {
  signing_secret: string;
}

export interface RotateSecretResponse {
  id: string;
  signing_secret: string;
  previous_secret_expires_at: string | null;
}

export interface TestEventResponse {
  delivery_id: string;
  event_id: string;
  event_name: string;
}

export interface EndpointCreatePayload {
  name: string;
  url: string;
  events: string[];
  enabled: boolean;
}

export interface EndpointUpdatePayload {
  name?: string;
  url?: string;
  events?: string[];
  enabled?: boolean;
}

export interface DeliveryItem {
  id: string;
  endpoint_id: string;
  endpoint_name: string | null;
  event_name: string;
  event_id: string;
  status: DeliveryStatus;
  attempts: number;
  next_attempt_at: string;
  http_status: number | null;
  error_code: string | null;
  response_snippet: string | null;
  delivered_at: string | null;
  created_at: string;
}

export interface DeliveryDetail extends DeliveryItem {
  payload: Record<string, unknown>;
}

export interface DeliveryListResponse {
  items: DeliveryItem[];
  total: number;
}

export interface EventTypeItem {
  name: string;
  label_key: string;
  description_key: string | null;
}

export interface WebhooksPageProps {
  endpoints: EndpointItem[];
  deliveries: DeliveryItem[];
  deliveries_total: number;
  events: EventTypeItem[];
  can_manage: boolean;
}
