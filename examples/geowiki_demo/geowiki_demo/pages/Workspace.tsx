import { Head, usePage } from '@inertiajs/react';
import { PageShell } from '@simple-module-py/ui/components/PageShell';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';
import { useState } from 'react';
import { toast } from 'sonner';

import { ChatPanel } from '../ui/components/ChatPanel';
import { ParcelMap } from '../ui/components/ParcelMap';
import {
  type Campaign,
  type Parcel,
  type ParcelStatus,
  type QuickClassificationOut,
  quickClassifyParcel,
  resetParcels,
} from '../ui/utils/api';
import { keys, useT } from '../ui/utils/i18n';

interface WorkspaceProps {
  agentId: string;
  campaign: Campaign;
  initialParcels: Parcel[];
  aiSlots: Record<string, boolean>;
}

const STATUS_BADGE: Record<ParcelStatus, string> = {
  open: 'bg-blue-100 text-blue-800 dark:bg-blue-900/40 dark:text-blue-200',
  submitted: 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200',
  accepted: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200',
  to_fix: 'bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-200',
};

const STATUS_KEYS: Record<ParcelStatus, string> = {
  open: keys.geowiki_demo.workspace.status.open,
  submitted: keys.geowiki_demo.workspace.status.submitted,
  accepted: keys.geowiki_demo.workspace.status.accepted,
  to_fix: keys.geowiki_demo.workspace.status.to_fix,
};

export default function Workspace({
  agentId,
  campaign,
  initialParcels,
  aiSlots,
}: WorkspaceProps) {
  const t = useT();
  const page = usePage<{ csrfToken?: string }>();
  const csrfToken = page.props.csrfToken ?? '';

  const [parcels, setParcels] = useState<Parcel[]>(initialParcels);
  const [selectedId, setSelectedId] = useState<string | null>(initialParcels[0]?.id ?? null);
  const [highlightedId, setHighlightedId] = useState<string | null>(null);
  const [proposedOverlay, setProposedOverlay] = useState<{
    parcelId: string;
    polygon: number[][];
    rationale: string;
  } | null>(null);
  const [classifying, setClassifying] = useState(false);
  const [quickResult, setQuickResult] = useState<QuickClassificationOut | null>(null);

  const selectedParcel = parcels.find((p) => p.id === selectedId) ?? null;

  const handleQuickClassify = async () => {
    if (!selectedParcel || classifying) return;
    setClassifying(true);
    setQuickResult(null);
    try {
      const result = await quickClassifyParcel(selectedParcel.id, csrfToken);
      setQuickResult(result);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Quick classify failed');
    } finally {
      setClassifying(false);
    }
  };

  const handleReset = async () => {
    try {
      const fresh = await resetParcels(csrfToken);
      setParcels(fresh);
      setHighlightedId(null);
      setProposedOverlay(null);
      setQuickResult(null);
      toast.success('Demo parcels reset');
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Reset failed');
    }
  };

  const handleParcelUpdated = (updated: Parcel) => {
    setParcels((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
    if (proposedOverlay?.parcelId === updated.id) {
      setProposedOverlay(null);
    }
  };

  return (
    <AuthenticatedLayout>
      <Head title={t(keys.geowiki_demo.workspace.title)} />
      <PageShell
        title={t(keys.geowiki_demo.workspace.title)}
        description={t(keys.geowiki_demo.workspace.subtitle)}
        actions={
          <div className="flex items-center gap-2">
            <a
              href="/ai/"
              className="rounded-md border px-3 py-1.5 text-xs font-medium hover:bg-muted"
            >
              {t(keys.geowiki_demo.workspace.aiSettings)}
            </a>
            <Button type="button" size="sm" variant="outline" onClick={handleReset}>
              {t(keys.geowiki_demo.workspace.reset)}
            </Button>
          </div>
        }
      >
        <div className="mb-4 flex flex-wrap items-center gap-2 text-xs">
          <span className="font-medium text-muted-foreground">
            {t(keys.geowiki_demo.workspace.slotsLabel)}:
          </span>
          {Object.entries(aiSlots).map(([slot, ok]) => (
            <span
              key={slot}
              className={`rounded-full px-2 py-0.5 font-mono ${
                ok
                  ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                  : 'bg-muted text-muted-foreground'
              }`}
            >
              {slot}: {ok ? 'ready' : 'off'}
            </span>
          ))}
          <span className="ml-auto text-muted-foreground">{campaign.title}</span>
        </div>

        <div className="grid gap-4 lg:grid-cols-12">
          <div className="space-y-4 lg:col-span-6">
            <div>
              <h2 className="mb-2 text-sm font-semibold">
                {t(keys.geowiki_demo.workspace.mapHeading)}
              </h2>
              <ParcelMap
                parcels={parcels}
                selectedId={selectedId}
                highlightedId={highlightedId}
                proposedOverlay={proposedOverlay}
                onSelect={setSelectedId}
              />
            </div>

            <div className="rounded-lg border bg-card p-3">
              <div className="mb-2 flex items-center justify-between">
                <h2 className="text-sm font-semibold">
                  {t(keys.geowiki_demo.workspace.parcelsHeading)}
                </h2>
                {selectedParcel && (
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    data-testid="quick-classify-btn"
                    disabled={classifying}
                    onClick={handleQuickClassify}
                  >
                    {classifying
                      ? t(keys.geowiki_demo.workspace.classifying)
                      : t(keys.geowiki_demo.workspace.quickClassify)}
                  </Button>
                )}
              </div>

              <div className="space-y-2">
                {parcels.map((parcel) => (
                  <button
                    key={parcel.id}
                    type="button"
                    data-testid={`parcel-row-${parcel.id}`}
                    onClick={() => setSelectedId(parcel.id)}
                    className={`flex w-full items-center justify-between rounded-md border p-2.5 text-left text-xs transition ${
                      parcel.id === selectedId ? 'border-primary bg-primary/5' : 'hover:bg-muted/50'
                    }`}
                  >
                    <div className="flex items-center gap-2.5">
                      <img
                        src={`/api/geowiki-demo/parcels/${parcel.id}/patch.png`}
                        alt={parcel.id}
                        className="h-9 w-9 rounded border object-cover"
                      />
                      <div>
                        <div className="font-semibold">
                          {parcel.id} — {parcel.name}
                        </div>
                        <div className="text-muted-foreground">
                          {parcel.land_cover} · {parcel.area_ha}{' '}
                          {t(keys.geowiki_demo.workspace.areaHa)} ·{' '}
                          {t(keys.geowiki_demo.workspace.ndvi)} {parcel.ndvi_mean}
                        </div>
                      </div>
                    </div>
                    <span
                      data-testid={`parcel-status-${parcel.id}`}
                      className={`rounded-full px-2 py-0.5 font-medium ${STATUS_BADGE[parcel.status]}`}
                    >
                      {t(STATUS_KEYS[parcel.status])}
                    </span>
                  </button>
                ))}
              </div>

              {quickResult && (
                <div
                  data-testid="quick-classify-result"
                  className="mt-3 rounded-md border border-emerald-500/40 bg-emerald-50/70 p-2.5 text-xs dark:bg-emerald-950/30"
                >
                  <div className="font-semibold">
                    Quick Classify ({quickResult.parcel_id} · {quickResult.tier} ·{' '}
                    {quickResult.model_name}): {quickResult.classification.land_cover} (
                    {Math.round(quickResult.classification.confidence * 100)}%)
                  </div>
                  <div className="mt-0.5 text-muted-foreground">
                    {quickResult.classification.rationale}
                  </div>
                </div>
              )}
            </div>
          </div>

          <div className="lg:col-span-6">
            <ChatPanel
              agentId={agentId}
              campaignId={campaign.id}
              csrfToken={csrfToken}
              selectedParcel={selectedParcel}
              onMapHighlight={(id) => {
                setHighlightedId(id);
                setSelectedId(id);
              }}
              onMapProposal={setProposedOverlay}
              onParcelUpdated={handleParcelUpdated}
            />
          </div>
        </div>
      </PageShell>
    </AuthenticatedLayout>
  );
}
