/** Interactive HITL confirmation card for draft-creating tool actions. */

import { Badge } from '@simple-module-py/ui/components/ui/badge';
import { Button } from '@simple-module-py/ui/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@simple-module-py/ui/components/ui/card';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { Check, ShieldAlert, X } from 'lucide-react';
import { useState } from 'react';

import { keys, useT } from '../utils/i18n';
import type { PendingApprovalItem } from '../utils/types';
import { formatToolIdentifier } from './ToolCallPill';

export type ApprovalCardProps = {
  approval: PendingApprovalItem;
  disabled?: boolean;
  onDecide: (approval: PendingApprovalItem, approved: boolean, denialReason?: string) => void;
};

function formatArgValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function formatFieldLabel(key: string): string {
  return key
    .replace(/[_-]+/g, ' ')
    .trim()
    .replace(/^\w/, (ch) => ch.toUpperCase());
}

export function ApprovalCard({ approval, disabled = false, onDecide }: ApprovalCardProps) {
  const { t } = useT();
  const [denialReason, setDenialReason] = useState('');
  const [submitting, setSubmitting] = useState<'approve' | 'deny' | null>(null);

  const { provider, action } = formatToolIdentifier(approval.toolName);
  const entries = Object.entries(approval.args ?? {});
  const isBusy = disabled || submitting !== null;

  const handleDecision = (approved: boolean) => {
    setSubmitting(approved ? 'approve' : 'deny');
    onDecide(approval, approved, approved ? undefined : denialReason.trim() || undefined);
  };

  return (
    <Card
      className="border-amber-500/40 bg-amber-500/5"
      data-testid="chat-approval-card"
      data-tool-call-id={approval.toolCallId}
    >
      <CardHeader className="pb-3">
        <div className="flex items-center gap-2">
          <ShieldAlert className="size-4 shrink-0 text-amber-600" aria-hidden="true" />
          <CardTitle className="text-sm">{t(keys.chat.approval.title)}</CardTitle>
        </div>
        <CardDescription className="text-xs">{t(keys.chat.approval.subtitle)}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          {provider && (
            <span className="inline-flex items-center gap-1.5">
              <span className="text-muted-foreground">{t(keys.chat.approval.provider_label)}:</span>
              <Badge variant="secondary" className="capitalize">
                {provider}
              </Badge>
            </span>
          )}
          <span className="inline-flex items-center gap-1.5">
            <span className="text-muted-foreground">{t(keys.chat.approval.action_label)}:</span>
            <span className="font-medium text-foreground">{action}</span>
          </span>
        </div>

        {entries.length > 0 && (
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 rounded-md border bg-background/80 p-2.5">
            {entries.map(([key, value]) => (
              <div key={key} className="contents">
                <dt className="font-medium text-muted-foreground">{formatFieldLabel(key)}</dt>
                <dd className="min-w-0 break-words text-foreground">{formatArgValue(value)}</dd>
              </div>
            ))}
          </dl>
        )}

        <Input
          type="text"
          value={denialReason}
          disabled={isBusy}
          onChange={(event) => setDenialReason(event.target.value)}
          placeholder={t(keys.chat.approval.denial_reason_placeholder)}
          aria-label={t(keys.chat.approval.denial_reason_placeholder)}
          className="h-8 text-xs"
        />
      </CardContent>
      <CardFooter className="flex justify-end gap-2 pt-0">
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={isBusy}
          onClick={() => handleDecision(false)}
        >
          <X className="mr-1 size-3.5" aria-hidden="true" />
          {submitting === 'deny' ? t(keys.chat.approval.denying) : t(keys.chat.approval.deny)}
        </Button>
        <Button type="button" size="sm" disabled={isBusy} onClick={() => handleDecision(true)}>
          <Check className="mr-1 size-3.5" aria-hidden="true" />
          {submitting === 'approve'
            ? t(keys.chat.approval.approving)
            : t(keys.chat.approval.approve)}
        </Button>
      </CardFooter>
    </Card>
  );
}
