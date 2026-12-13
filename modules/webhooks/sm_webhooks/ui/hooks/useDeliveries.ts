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
  // Track the latest requested query separately from displayed offset so refresh()
  // never cancels a pending filter reset back to an older page offset.
  const requestedRef = useRef({ endpointFilter: '', statusFilter: '', offset: 0 });
  const prevPropsRef = useRef({ initialDeliveries, initialTotal });

  const fetchDeliveries = useCallback(
    async (nextEndpoint: string, nextStatus: string, nextOffset: number) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      const gen = ++requestGenRef.current;
      requestedRef.current = {
        endpointFilter: nextEndpoint,
        statusFilter: nextStatus,
        offset: nextOffset,
      };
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

  // Sync server props only when server props actually change or a filtered endpoint disappears.
  useEffect(() => {
    const propsChanged =
      prevPropsRef.current.initialDeliveries !== initialDeliveries ||
      prevPropsRef.current.initialTotal !== initialTotal;
    prevPropsRef.current = { initialDeliveries, initialTotal };

    const endpointStillExists = !endpointFilter || endpoints.some((ep) => ep.id === endpointFilter);
    if (!endpointStillExists) {
      abortRef.current?.abort();
      requestGenRef.current += 1;
      setEndpointFilter('');
      setOffset(0);
      requestedRef.current = { endpointFilter: '', statusFilter, offset: 0 };
      if (statusFilter) {
        void fetchDeliveries('', statusFilter, 0);
      } else {
        setDeliveries(initialDeliveries);
        setTotal(initialTotal);
      }
      return;
    }
    if (propsChanged && !endpointFilter && !statusFilter && requestedRef.current.offset === 0) {
      setDeliveries(initialDeliveries);
      setTotal(initialTotal);
    }
  }, [initialDeliveries, initialTotal, endpoints, endpointFilter, statusFilter, fetchDeliveries]);

  useEffect(() => () => abortRef.current?.abort(), []);

  function setEndpoint(value: string) {
    setEndpointFilter(value);
    void fetchDeliveries(value, requestedRef.current.statusFilter, 0);
  }

  function setStatus(value: string) {
    setStatusFilter(value);
    void fetchDeliveries(requestedRef.current.endpointFilter, value, 0);
  }

  function setPageOffset(nextOffset: number) {
    const clamped = Math.max(0, nextOffset);
    void fetchDeliveries(
      requestedRef.current.endpointFilter,
      requestedRef.current.statusFilter,
      clamped,
    );
  }

  const refresh = useCallback(() => {
    const { endpointFilter: ep, statusFilter: st, offset: off } = requestedRef.current;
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
