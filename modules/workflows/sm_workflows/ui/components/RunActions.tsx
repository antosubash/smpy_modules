import { Button } from '@simple-module-py/ui/components/ui/button';

import type { RunAction } from '../hooks/useRunAction';
import { cancelRun, retryRun } from '../utils/api';
import { keys, useT } from '../utils/i18n';
import { ACTIVE_STATUSES, type RunDetail } from '../utils/types';

interface RunActionsProps {
  run: RunDetail;
  canManage: boolean;
  action: RunAction;
}

/** Cancel for an active run, Retry for a failed one; nothing without `workflows.manage`. */
export function RunActions({ run, canManage, action }: RunActionsProps) {
  const { t } = useT();
  if (!canManage) return null;
  const copy = keys.workflows.actions;
  return (
    <div className="flex flex-wrap gap-2">
      {ACTIVE_STATUSES.has(run.status) && (
        <Button
          type="button"
          variant="destructive"
          disabled={action.busy}
          onClick={() => action.perform(() => cancelRun(run.id))}
        >
          {t(copy.cancel)}
        </Button>
      )}
      {run.status === 'failed' && (
        <Button
          type="button"
          disabled={action.busy}
          onClick={() => action.perform(() => retryRun(run.id))}
        >
          {t(copy.retry)}
        </Button>
      )}
    </div>
  );
}
