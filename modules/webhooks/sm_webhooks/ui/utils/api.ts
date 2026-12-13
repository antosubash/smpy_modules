/** Webhooks admin JSON API client (`apiFetch` adds the session CSRF token to writes). */

import { type ApiResult, apiFetch } from '@simple-module-py/ui/lib/api';

import type {
  DeliveryDetail,
  DeliveryItem,
  DeliveryListResponse,
  EndpointCreatedResponse,
  EndpointCreatePayload,
  EndpointItem,
  EndpointUpdatePayload,
  RotateSecretResponse,
  TestEventResponse,
} from './types';

const API_BASE = '/api/webhooks';

export function createEndpoint(
  body: EndpointCreatePayload,
): Promise<ApiResult<EndpointCreatedResponse>> {
  return apiFetch<EndpointCreatedResponse>(`${API_BASE}/endpoints`, {
    method: 'POST',
    json: body,
  });
}

export function updateEndpoint(
  id: string,
  body: EndpointUpdatePayload,
): Promise<ApiResult<EndpointItem>> {
  return apiFetch<EndpointItem>(`${API_BASE}/endpoints/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    json: body,
  });
}

export function deleteEndpoint(id: string): Promise<ApiResult<null>> {
  return apiFetch<null>(`${API_BASE}/endpoints/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  });
}

export function rotateEndpointSecret(id: string): Promise<ApiResult<RotateSecretResponse>> {
  return apiFetch<RotateSecretResponse>(
    `${API_BASE}/endpoints/${encodeURIComponent(id)}/rotate-secret`,
    { method: 'POST' },
  );
}

export function sendTestEvent(id: string): Promise<ApiResult<TestEventResponse>> {
  return apiFetch<TestEventResponse>(`${API_BASE}/endpoints/${encodeURIComponent(id)}/test`, {
    method: 'POST',
  });
}

export function listDeliveries(
  filters: {
    endpointId?: string;
    status?: string;
    limit?: number;
    offset?: number;
  },
  signal?: AbortSignal,
): Promise<ApiResult<DeliveryListResponse>> {
  const params = new URLSearchParams();
  if (filters.endpointId) params.set('endpoint_id', filters.endpointId);
  if (filters.status) params.set('status', filters.status);
  if (filters.limit !== undefined) params.set('limit', String(filters.limit));
  if (filters.offset !== undefined && filters.offset > 0) {
    params.set('offset', String(filters.offset));
  }
  const qs = params.toString();
  return apiFetch<DeliveryListResponse>(
    qs ? `${API_BASE}/deliveries?${qs}` : `${API_BASE}/deliveries`,
    signal ? { signal } : undefined,
  );
}

export function getDeliveryDetail(id: string): Promise<ApiResult<DeliveryDetail>> {
  return apiFetch<DeliveryDetail>(`${API_BASE}/deliveries/${encodeURIComponent(id)}`);
}

export function redeliverWebhook(id: string): Promise<ApiResult<DeliveryItem>> {
  return apiFetch<DeliveryItem>(`${API_BASE}/deliveries/${encodeURIComponent(id)}/redeliver`, {
    method: 'POST',
  });
}
