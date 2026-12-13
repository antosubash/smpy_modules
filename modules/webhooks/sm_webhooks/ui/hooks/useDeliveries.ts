/** Race-safe, paginated delivery log state synchronized with Inertia reloads. */

import { useCallback, useEffect, useRef, useState } from 'react';

import { listDeliveries } from '../utils/api';
import { keys, useT } from '../utils/i18n';
import type { DeliveryItem, EndpointItem } from '../utils/types';

export const DELIVERIES_PAGE_SIZE = 50;

export function useDeliveries(
  initialDeliveries: DeliveryItem[],
  initialTotal: number,
  endpoints: EndpointItem[],
) {
  const { t } = useT();
  const [deliveries, setDeliveries] = useState<DeliveryItem[]>(initialDeliveries);
  const [total, setTotal] = useState<number>(initialTotal);
  const [endpointFilter, setEndpointFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const requestGenRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);

  const fetchDeliveries = useCallback(
    async (nextEndpoint: string, nextStatus: string, nextOffset: number) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      const gen = ++requestGenRef.current;
      setError(null);

      try {
        const res = await listDeliveries(
          {
            endpointId: nextEndpoint,
            status: nextStatus,
            limit: DELIVERIES_PAGE_SIZE,
            offset: nextOffset,
          },
          controller.signal,
        );
        if (gen !== requestGenRef.current) return;
        if (res.ok && res.data) {
          setDeliveries(res.data.items);
          setTotal(res.data.total);
        } else {
          setError(t(keys.webhooks.deliveries.load_failed));
        }
      } catch {
        if (gen !== requestGenRef.current || controller.signal.aborted) return;
        setError(t(keys.webhooks.deliveries.load_failed));
      }
    },
    [t],
  );

  // Clear endpointFilter if that endpoint was deleted, and sync server props when unfiltered.
  useEffect(() => {
    const endpointStillExists = !endpointFilter || endpoints.some((ep) => ep.id === endpointFilter);
    if (!endpointStillExists) {
      setEndpointFilter('');
      setOffset(0);
      setDeliveries(initialDeliveries);
      setTotal(initialTotal);
      return;
    }
    if (!endpointFilter && !statusFilter && offset === 0) {
      setDeliveries(initialDeliveries);
      setTotal(initialTotal);
    }
  }, [initialDeliveries, initialTotal, endpoints, endpointFilter, statusFilter, offset]);

  useEffect(() => () => abortRef.current?.abort(), []);

  function setEndpoint(value: string) {
    setEndpointFilter(value);
    setOffset(0);
    void fetchDeliveries(value, statusFilter, 0);
  }

  function setStatus(value: string) {
    setStatusFilter(value);
    setOffset(0);
    void fetchDeliveries(endpointFilter, value, 0);
  }

  function setPageOffset(nextOffset: number) {
    const clamped = Math.max(0, nextOffset);
    setOffset(clamped);
    void fetchDeliveries(endpointFilter, statusFilter, clamped);
  }

  function refresh() {
    void fetchDeliveries(endpointFilter, statusFilter, offset);
  }

  return {
    deliveries,
    total,
    endpointFilter,
    statusFilter,
    offset,
    pageSize: DELIVERIES_PAGE_SIZE,
    error,
    setError,
    setEndpoint,
    setStatus,
    setPageOffset,
    refresh,
  };
}
