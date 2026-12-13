/** Admin Webhooks console (`/admin/webhooks`, `Webhooks/Index`). */

import { Head, router } from '@inertiajs/react';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Badge } from '@simple-module-py/ui/components/ui/badge';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { AdminLayout } from '@simple-module-py/ui/layouts/AdminLayout';
import { useState } from 'react';
import { toast } from 'sonner';

import { DeliveriesTable } from '../ui/components/DeliveriesTable';
import { DeliveryDetailModal } from '../ui/components/DeliveryDetailModal';
import { EndpointFormDialog } from '../ui/components/EndpointFormDialog';
import { EndpointsTable } from '../ui/components/EndpointsTable';
import { SecretOnceBanner } from '../ui/components/SecretOnceBanner';
import {
  createEndpoint,
  deleteEndpoint,
  getDeliveryDetail,
  listDeliveries,
  redeliverWebhook,
  rotateEndpointSecret,
  sendTestEvent,
  updateEndpoint,
} from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import type {
  DeliveryDetail,
  DeliveryItem,
  EndpointCreatePayload,
  EndpointItem,
  WebhooksPageProps,
} from '../ui/utils/types';

function WebhooksIndex({
  endpoints,
  deliveries: initialDeliveries,
  events,
  can_manage: canManage,
}: WebhooksPageProps) {
  const { t } = useT();
  const pageCopy = keys.webhooks.page;
  const epCopy = keys.webhooks.endpoints;
  const delCopy = keys.webhooks.deliveries;

  const [tab, setTab] = useState<'endpoints' | 'deliveries'>('endpoints');
  const [deliveries, setDeliveries] = useState<DeliveryItem[]>(initialDeliveries);
  const [endpointFilter, setEndpointFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<EndpointItem | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [redeliveringId, setRedeliveringId] = useState<string | null>(null);
  const [deliveryError, setDeliveryError] = useState<string | null>(null);
  const [revealedSecret, setRevealedSecret] = useState<string | null>(null);
  const [detail, setDetail] = useState<DeliveryDetail | null>(null);

  async function refreshDeliveries(nextEndpoint = endpointFilter, nextStatus = statusFilter) {
    setDeliveryError(null);
    const res = await listDeliveries({
      endpointId: nextEndpoint || undefined,
      status: nextStatus || undefined,
    });
    if (res.ok && res.data) {
      setDeliveries(res.data.items);
    }
  }

  function handleEndpointFilter(value: string) {
    setEndpointFilter(value);
    void refreshDeliveries(value, statusFilter);
  }

  function handleStatusFilter(value: string) {
    setStatusFilter(value);
    void refreshDeliveries(endpointFilter, value);
  }

  async function handleFormSubmit(payload: EndpointCreatePayload) {
    setSubmitting(true);
    setFormError(null);
    const res = editing ? await updateEndpoint(editing.id, payload) : await createEndpoint(payload);
    setSubmitting(false);
    if (!res.ok) {
      setFormError(
        typeof res.error === 'string' && res.error ? res.error : t(epCopy.action_failed),
      );
      return;
    }
    setFormOpen(false);
    setEditing(null);
    if (
      !editing &&
      res.data &&
      'signing_secret' in res.data &&
      typeof res.data.signing_secret === 'string'
    ) {
      setRevealedSecret(res.data.signing_secret);
      toast.success(t(epCopy.created));
    } else {
      toast.success(t(epCopy.updated));
    }
    router.reload({ only: ['endpoints', 'deliveries', 'deliveries_total'] });
  }

  async function handleToggle(ep: EndpointItem) {
    setBusyId(ep.id);
    const res = await updateEndpoint(ep.id, { enabled: !ep.enabled });
    setBusyId(null);
    if (res.ok) {
      toast.success(t(epCopy.updated));
      router.reload({ only: ['endpoints'] });
    } else {
      toast.error(t(epCopy.action_failed));
    }
  }

  async function handleRotate(ep: EndpointItem) {
    setBusyId(ep.id);
    const res = await rotateEndpointSecret(ep.id);
    setBusyId(null);
    if (res.ok && res.data) {
      setRevealedSecret(res.data.signing_secret);
      toast.success(t(epCopy.rotated));
      router.reload({ only: ['endpoints'] });
    } else {
      toast.error(t(epCopy.action_failed));
    }
  }

  async function handleTest(ep: EndpointItem) {
    setBusyId(ep.id);
    const res = await sendTestEvent(ep.id);
    setBusyId(null);
    if (res.ok) {
      toast.success(t(epCopy.test_queued));
      void refreshDeliveries();
      router.reload({ only: ['deliveries', 'deliveries_total'] });
    } else {
      toast.error(t(epCopy.action_failed));
    }
  }

  async function handleDelete(ep: EndpointItem) {
    setBusyId(ep.id);
    const res = await deleteEndpoint(ep.id);
    setBusyId(null);
    if (res.ok) {
      toast.success(t(epCopy.deleted));
      router.reload({ only: ['endpoints', 'deliveries', 'deliveries_total'] });
    } else {
      toast.error(t(epCopy.action_failed));
    }
  }

  async function handleInspect(id: string) {
    const res = await getDeliveryDetail(id);
    if (res.ok && res.data) {
      setDetail(res.data);
    } else {
      setDeliveryError(t(delCopy.detail_load_failed));
    }
  }

  async function handleRedeliver(id: string) {
    setRedeliveringId(id);
    setDeliveryError(null);
    const res = await redeliverWebhook(id);
    setRedeliveringId(null);
    if (res.ok) {
      toast.success(t(delCopy.redeliver_queued));
      void refreshDeliveries();
      router.reload({ only: ['deliveries', 'deliveries_total'] });
    } else if (res.status === 409) {
      setDeliveryError(t(delCopy.redeliver_not_allowed));
    } else {
      setDeliveryError(t(delCopy.redeliver_failed));
    }
  }

  return (
    <>
      <Head title={t(pageCopy.title)} />
      <PageShell
        title={t(pageCopy.title)}
        description={t(pageCopy.subtitle)}
        actions={
          <div className="flex items-center gap-2">
            {!canManage && (
              <Badge variant="secondary" data-testid="read-only-badge">
                {t(pageCopy.read_only)}
              </Badge>
            )}
            <Button type="button" variant="outline" size="sm" onClick={() => router.reload()}>
              {t(pageCopy.refresh)}
            </Button>
            {canManage && (
              <Button
                type="button"
                size="sm"
                onClick={() => {
                  setEditing(null);
                  setFormError(null);
                  setFormOpen(true);
                }}
              >
                {t(pageCopy.new_endpoint)}
              </Button>
            )}
          </div>
        }
      >
        <div className="space-y-4">
          {revealedSecret && (
            <SecretOnceBanner secret={revealedSecret} onDismiss={() => setRevealedSecret(null)} />
          )}

          <div className="flex gap-2 border-b pb-2">
            <Button
              type="button"
              size="sm"
              variant={tab === 'endpoints' ? 'default' : 'ghost'}
              onClick={() => setTab('endpoints')}
            >
              {t(pageCopy.tab_endpoints)}
            </Button>
            <Button
              type="button"
              size="sm"
              variant={tab === 'deliveries' ? 'default' : 'ghost'}
              onClick={() => setTab('deliveries')}
            >
              {t(pageCopy.tab_deliveries)}
            </Button>
          </div>

          {tab === 'endpoints' ? (
            <EndpointsTable
              endpoints={endpoints}
              canManage={canManage}
              busyId={busyId}
              onEdit={(ep) => {
                setEditing(ep);
                setFormError(null);
                setFormOpen(true);
              }}
              onToggle={(ep) => void handleToggle(ep)}
              onRotate={(ep) => void handleRotate(ep)}
              onTest={(ep) => void handleTest(ep)}
              onDelete={(ep) => void handleDelete(ep)}
            />
          ) : (
            <DeliveriesTable
              deliveries={deliveries}
              endpoints={endpoints}
              endpointFilter={endpointFilter}
              statusFilter={statusFilter}
              canManage={canManage}
              redeliveringId={redeliveringId}
              error={deliveryError}
              onEndpointFilterChange={handleEndpointFilter}
              onStatusFilterChange={handleStatusFilter}
              onInspect={(id) => void handleInspect(id)}
              onRedeliver={(id) => void handleRedeliver(id)}
            />
          )}
        </div>

        <EndpointFormDialog
          open={formOpen}
          editing={editing}
          events={events}
          submitting={submitting}
          error={formError}
          onClose={() => {
            setFormOpen(false);
            setEditing(null);
          }}
          onSubmit={(payload) => void handleFormSubmit(payload)}
        />
        <DeliveryDetailModal detail={detail} onClose={() => setDetail(null)} />
      </PageShell>
    </>
  );
}

WebhooksIndex.layout = [AdminLayout];
export default WebhooksIndex;
