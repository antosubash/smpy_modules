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
import { EndpointConfirmDialog, type PendingConfirm } from '../ui/components/EndpointConfirmDialog';
import { EndpointFormDialog } from '../ui/components/EndpointFormDialog';
import { EndpointsTable } from '../ui/components/EndpointsTable';
import { SecretOnceBanner } from '../ui/components/SecretOnceBanner';
import { useDeliveries } from '../ui/hooks/useDeliveries';
import {
  createEndpoint,
  deleteEndpoint,
  getDeliveryDetail,
  redeliverWebhook,
  rotateEndpointSecret,
  sendTestEvent,
  updateEndpoint,
} from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';
import type {
  DeliveryDetail,
  EndpointCreatePayload,
  EndpointItem,
  WebhooksPageProps,
} from '../ui/utils/types';

function WebhooksIndex({
  endpoints,
  deliveries: initialDeliveries,
  deliveries_total: initialDeliveriesTotal,
  events,
  can_manage: canManage,
}: WebhooksPageProps) {
  const { t } = useT();
  const pageCopy = keys.webhooks.page;
  const epCopy = keys.webhooks.endpoints;
  const delCopy = keys.webhooks.deliveries;

  const [tab, setTab] = useState<'endpoints' | 'deliveries'>('endpoints');
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<EndpointItem | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [redeliveringId, setRedeliveringId] = useState<string | null>(null);
  const [revealedSecret, setRevealedSecret] = useState<string | null>(null);
  const [detail, setDetail] = useState<DeliveryDetail | null>(null);
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirm>(null);

  const deliveryState = useDeliveries(initialDeliveries, initialDeliveriesTotal, endpoints);

  function openForm(endpoint: EndpointItem | null) {
    setEditing(endpoint);
    setFormError(null);
    setFormOpen(true);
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

  async function handleConfirmedAction() {
    if (!pendingConfirm) return;
    const { kind, endpoint } = pendingConfirm;
    setPendingConfirm(null);
    setBusyId(endpoint.id);
    if (kind === 'rotate') {
      const res = await rotateEndpointSecret(endpoint.id);
      setBusyId(null);
      if (res.ok && res.data) {
        setRevealedSecret(res.data.signing_secret);
        toast.success(t(epCopy.rotated));
        router.reload({ only: ['endpoints'] });
      } else {
        toast.error(t(epCopy.action_failed));
      }
      return;
    }
    const res = await deleteEndpoint(endpoint.id);
    setBusyId(null);
    if (res.ok) {
      toast.success(t(epCopy.deleted));
      router.reload({ only: ['endpoints', 'deliveries', 'deliveries_total'] });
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
      deliveryState.refresh();
    } else {
      toast.error(t(epCopy.action_failed));
    }
  }

  async function handleInspect(id: string) {
    const res = await getDeliveryDetail(id);
    if (res.ok && res.data) {
      setDetail(res.data);
    } else {
      deliveryState.setError(t(delCopy.detail_load_failed));
    }
  }

  async function handleRedeliver(id: string) {
    setRedeliveringId(id);
    deliveryState.setError(null);
    const res = await redeliverWebhook(id);
    setRedeliveringId(null);
    if (res.ok) {
      toast.success(t(delCopy.redeliver_queued));
      deliveryState.refresh();
    } else if (res.status === 409) {
      deliveryState.setError(t(delCopy.redeliver_not_allowed));
    } else {
      deliveryState.setError(t(delCopy.redeliver_failed));
    }
  }

  function handleRefresh() {
    router.reload({ only: ['endpoints', 'deliveries', 'deliveries_total'] });
    if (tab === 'deliveries') {
      deliveryState.refresh();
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
            <Button type="button" variant="outline" size="sm" onClick={handleRefresh}>
              {t(pageCopy.refresh)}
            </Button>
            {canManage && (
              <Button type="button" size="sm" onClick={() => openForm(null)}>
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
              onEdit={openForm}
              onToggle={(ep) => void handleToggle(ep)}
              onRotate={(ep) => setPendingConfirm({ kind: 'rotate', endpoint: ep })}
              onTest={(ep) => void handleTest(ep)}
              onDelete={(ep) => setPendingConfirm({ kind: 'delete', endpoint: ep })}
            />
          ) : (
            <DeliveriesTable
              deliveries={deliveryState.deliveries}
              total={deliveryState.total}
              offset={deliveryState.offset}
              pageSize={deliveryState.pageSize}
              endpoints={endpoints}
              endpointFilter={deliveryState.endpointFilter}
              statusFilter={deliveryState.statusFilter}
              canManage={canManage}
              redeliveringId={redeliveringId}
              error={deliveryState.error}
              onEndpointFilterChange={deliveryState.setEndpoint}
              onStatusFilterChange={deliveryState.setStatus}
              onPageChange={deliveryState.setPageOffset}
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
        <EndpointConfirmDialog
          pending={pendingConfirm}
          onCancel={() => setPendingConfirm(null)}
          onConfirm={() => void handleConfirmedAction()}
        />
      </PageShell>
    </>
  );
}

WebhooksIndex.layout = [AdminLayout];
export default WebhooksIndex;
