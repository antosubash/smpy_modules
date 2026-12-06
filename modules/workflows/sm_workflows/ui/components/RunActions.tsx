import { ConfirmActionDialog } from '@simple-module-py/ui/components/ConfirmActionDialog';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { Ban } from 'lucide-react';
import { useState } from 'react';

import type { RunAction } from '../hooks/useRunAction';
import { cancelRun, retryRun } from '../utils/api';
import { keys, useT } from '../utils/i18n';
import { ACTIVE_STATUSES, type RunDetail } from '../utils/types';

interface RunActionsProps {
  run: RunDetail;
  canManage: boolean;
  action: RunAction;
}

/** Cancel (after a confirmation) for an active run, Retry for a failed one; nothing without `workflows.manage`. */
export function RunActions({ run, canManage, action }: RunActionsProps) {
  const { t } = useT();
  const [confirming, setConfirming] = useState(false);
  if (!canManage) return null;
  const copy = keys.workflows.actions;
  return (
    <div className="flex flex-wrap gap-2">
      {ACTIVE_STATUSES.has(run.status) && (
        <Button
          type="button"
          variant="destructive"
          disabled={action.busy}
          onClick={() => setConfirming(true)}
        >
          {t(copy.cancel)}
        </Button>
      )}
      {run.status === 'failed' && (
        <Button
          type="button"
          disabled={action.busy}
          onClick={() => action.perform(() => retryRun(run.id), undefined, copy.retried_toast)}
        >
          {t(copy.retry)}
        </Button>
      )}
      <ConfirmActionDialog
        open={confirming}
        onOpenChange={setConfirming}
        icon={Ban}
        title={t(copy.cancel_title)}
        description={t(copy.cancel_description)}
        confirmLabel={t(copy.cancel_confirm)}
        cancelLabel={t(copy.dismiss)}
        onConfirm={() => {
          void action.perform(() => cancelRun(run.id), undefined, copy.cancelled_toast);
        }}
      />
    </div>
  );
}
