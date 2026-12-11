import { ConfirmActionDialog } from '@simple-module-py/ui/components/ConfirmActionDialog';
import { Badge } from '@simple-module-py/ui/components/ui/badge';
import { Button } from '@simple-module-py/ui/components/ui/button';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@simple-module-py/ui/components/ui/table';
import { RotateCcw } from 'lucide-react';
import { useState } from 'react';

import type { RunAction } from '../hooks/useRunAction';
import { replayRun } from '../utils/api';
import { keys, useT } from '../utils/i18n';
import { KIND_LABEL, STEP_CLOSED_LABEL, STEP_STATUS_LABEL } from '../utils/labels';
import type { StepRow } from '../utils/types';
import { jsonPreview } from './JsonBlock';

interface StepTimelineProps {
  runId: string;
  steps: StepRow[];
  /** False once the run ended: a `waiting` step then shows as closed. */
  runActive: boolean;
  /** Replay is offered only to managers, and never while a worker holds the run. */
  canReplay: boolean;
  action: RunAction;
}

export function StepTimeline({ runId, steps, runActive, canReplay, action }: StepTimelineProps) {
  const { t } = useT();
  const copy = keys.workflows.steps;
  const actions = keys.workflows.actions;
  const [replaySeq, setReplaySeq] = useState<number | null>(null);

  return (
    <section className="space-y-2">
      <h2 className="text-sm font-semibold">{t(copy.title)}</h2>
      <div className="max-w-full overflow-x-auto rounded-lg border" data-testid="step-timeline">
        <Table aria-label={t(copy.title)}>
          <TableHeader>
            <TableRow>
              <TableHead>{t(copy.col_seq)}</TableHead>
              <TableHead>{t(copy.col_name)}</TableHead>
              <TableHead>{t(copy.col_kind)}</TableHead>
              <TableHead>{t(copy.col_status)}</TableHead>
              <TableHead>{t(copy.col_attempts)}</TableHead>
              <TableHead>{t(copy.col_duration)}</TableHead>
              <TableHead>{t(copy.col_output)}</TableHead>
              {canReplay && <TableHead>{t(copy.col_actions)}</TableHead>}
            </TableRow>
          </TableHeader>
          <TableBody>
            {steps.length === 0 ? (
              <TableRow>
                <TableCell
                  colSpan={canReplay ? 8 : 7}
                  className="py-6 text-center text-muted-foreground"
                >
                  {t(copy.empty)}
                </TableCell>
              </TableRow>
            ) : (
              steps.map((step) => {
                const preview = step.error ?? jsonPreview(step.output);
                return (
                  <TableRow key={step.seq}>
                    <TableCell className="tabular-nums">{step.seq}</TableCell>
                    <TableCell className="font-mono text-sm whitespace-normal [overflow-wrap:anywhere]">
                      {step.name}
                    </TableCell>
                    <TableCell>{t(KIND_LABEL[step.kind])}</TableCell>
                    <TableCell>
                      <Badge variant={step.status === 'failed' ? 'destructive' : 'outline'}>
                        {t(
                          step.status === 'waiting' && !runActive
                            ? STEP_CLOSED_LABEL
                            : STEP_STATUS_LABEL[step.status],
                        )}
                      </Badge>
                    </TableCell>
                    <TableCell className="tabular-nums">{step.attempts}</TableCell>
                    <TableCell className="tabular-nums">
                      {step.duration_ms === null
                        ? ''
                        : t(copy.duration_ms, { ms: step.duration_ms })}
                    </TableCell>
                    <TableCell className="max-w-[11rem] xl:max-w-xs">
                      {/* An error wraps so it stays readable without a tooltip; output is clamped. */}
                      <div
                        className={
                          step.error ? 'whitespace-normal [overflow-wrap:anywhere]' : 'truncate'
                        }
                        title={preview}
                      >
                        {step.error ? (
                          <span className="text-sm text-destructive">{step.error}</span>
                        ) : (
                          <code className="text-xs">{preview}</code>
                        )}
                      </div>
                    </TableCell>
                    {canReplay && (
                      <TableCell className="whitespace-nowrap">
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={action.busy}
                          onClick={() => setReplaySeq(step.seq)}
                        >
                          {t(actions.replay)}
                        </Button>
                      </TableCell>
                    )}
                  </TableRow>
                );
              })
            )}
          </TableBody>
        </Table>
      </div>
      <ConfirmActionDialog
        open={replaySeq !== null}
        onOpenChange={(open) => {
          if (!open) setReplaySeq(null);
        }}
        icon={RotateCcw}
        title={t(actions.replay_title, { seq: replaySeq ?? 0 })}
        description={t(actions.replay_description, { seq: replaySeq ?? 0 })}
        confirmLabel={t(actions.replay_confirm)}
        cancelLabel={t(actions.dismiss)}
        onConfirm={() => {
          const seq = replaySeq;
          if (seq !== null)
            void action.perform(() => replayRun(runId, seq), undefined, actions.replayed_toast);
        }}
      />
    </section>
  );
}
