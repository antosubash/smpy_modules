/** Confirmation dialog for destructive webhook endpoint actions (rotate secret / delete). */

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@simple-module-py/ui/components/ui/alert-dialog';

import { keys, useT } from '../utils/i18n';
import type { EndpointItem } from '../utils/types';

export type PendingConfirm = { kind: 'rotate' | 'delete'; endpoint: EndpointItem } | null;

interface EndpointConfirmDialogProps {
  pending: PendingConfirm;
  onCancel: () => void;
  onConfirm: () => void;
}

export function EndpointConfirmDialog({
  pending,
  onCancel,
  onConfirm,
}: EndpointConfirmDialogProps) {
  const { t } = useT();
  const epCopy = keys.webhooks.endpoints;

  return (
    <AlertDialog
      open={pending !== null}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) onCancel();
      }}
    >
      <AlertDialogContent data-testid="endpoint-confirm-dialog">
        <AlertDialogHeader>
          <AlertDialogTitle>
            {pending?.kind === 'rotate'
              ? t(epCopy.confirm_rotate_title)
              : t(epCopy.confirm_delete_title)}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {pending
              ? t(pending.kind === 'rotate' ? epCopy.confirm_rotate : epCopy.confirm_delete, {
                  name: pending.endpoint.name,
                })
              : ''}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>{t(keys.webhooks.form.cancel)}</AlertDialogCancel>
          <AlertDialogAction onClick={onConfirm}>
            {pending?.kind === 'rotate' ? t(epCopy.action_rotate) : t(epCopy.action_delete)}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
