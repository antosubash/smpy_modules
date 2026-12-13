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
  const queryRef = useRef({ endpointFilter, statusFilter, offset });
  queryRef.current = { endpointFilter, statusFilter, offset };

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
          setOffset(nextOffset);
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

  // Sync server props when unfiltered, and recover cleanly if a filtered endpoint was deleted.
  useEffect(() => {
    const endpointStillExists = !endpointFilter || endpoints.some((ep) => ep.id === endpointFilter);
    if (!endpointStillExists) {
      abortRef.current?.abort();
      requestGenRef.current += 1;
      setEndpointFilter('');
      setOffset(0);
      if (statusFilter) {
        void fetchDeliveries('', statusFilter, 0);
      } else {
        setDeliveries(initialDeliveries);
        setTotal(initialTotal);
      }
      return;
    }
    if (!endpointFilter && !statusFilter && offset === 0) {
      setDeliveries(initialDeliveries);
      setTotal(initialTotal);
    }
  }, [
    initialDeliveries,
    initialTotal,
    endpoints,
    endpointFilter,
    statusFilter,
    offset,
    fetchDeliveries,
  ]);

  useEffect(() => () => abortRef.current?.abort(), []);

  function setEndpoint(value: string) {
    setEndpointFilter(value);
    void fetchDeliveries(value, queryRef.current.statusFilter, 0);
  }

  function setStatus(value: string) {
    setStatusFilter(value);
    void fetchDeliveries(queryRef.current.endpointFilter, value, 0);
  }

  function setPageOffset(nextOffset: number) {
    const clamped = Math.max(0, nextOffset);
    void fetchDeliveries(queryRef.current.endpointFilter, queryRef.current.statusFilter, clamped);
  }

  const refresh = useCallback(() => {
    const { endpointFilter: ep, statusFilter: st, offset: off } = queryRef.current;
    void fetchDeliveries(ep, st, off);
  }, [fetchDeliveries]);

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
