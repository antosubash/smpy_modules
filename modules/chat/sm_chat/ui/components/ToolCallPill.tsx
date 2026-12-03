/** Collapsible indicator pill for a single agent tool call. */

import { Badge } from '@simple-module-py/ui/components/ui/badge';
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Loader2,
  Wrench,
} from 'lucide-react';
import { useState } from 'react';

import { keys, useT } from '../utils/i18n';
import type { ToolCallActivity } from '../utils/types';

export function formatToolIdentifier(rawName: string): {
  provider: string | null;
  action: string;
} {
  const sep = rawName.indexOf('__');
  const provider = sep > 0 ? rawName.slice(0, sep) : null;
  const rawAction = sep > 0 ? rawName.slice(sep + 2) : rawName;
  const action = rawAction
    .replace(/[_-]+/g, ' ')
    .trim()
    .replace(/^\w/, (ch) => ch.toUpperCase());
  return { provider, action: action || rawName };
}

export type ToolCallPillProps = {
  toolCall: ToolCallActivity;
};

export function ToolCallPill({ toolCall }: ToolCallPillProps) {
  const { t } = useT();
  const [expanded, setExpanded] = useState(false);
  const { provider, action } = formatToolIdentifier(toolCall.toolName);
  const hasDetails = Boolean(toolCall.argsText || toolCall.result);

  const statusLabel =
    toolCall.status === 'running'
      ? t(keys.chat.tools.running, { tool: action })
      : toolCall.status === 'failed'
        ? t(keys.chat.tools.failed, { tool: action })
        : t(keys.chat.tools.completed, { tool: action });

  return (
    <div
      className="rounded-md border bg-muted/40 text-xs"
      data-testid="chat-tool-pill"
      data-tool-status={toolCall.status}
    >
      <button
        type="button"
        disabled={!hasDetails}
        onClick={() => setExpanded((open) => !open)}
        aria-expanded={hasDetails ? expanded : undefined}
        className="flex w-full items-center gap-2 px-2.5 py-1.5 text-left disabled:cursor-default"
      >
        {toolCall.status === 'running' ? (
          <Loader2 className="size-3.5 shrink-0 animate-spin text-primary" aria-hidden="true" />
        ) : toolCall.status === 'failed' ? (
          <AlertCircle className="size-3.5 shrink-0 text-destructive" aria-hidden="true" />
        ) : (
          <CheckCircle2 className="size-3.5 shrink-0 text-emerald-600" aria-hidden="true" />
        )}
        {provider ? (
          <Badge variant="secondary" className="px-1.5 py-0 text-[10px] font-medium capitalize">
            {provider}
          </Badge>
        ) : (
          <Wrench className="size-3 shrink-0 text-muted-foreground" aria-hidden="true" />
        )}
        <span className="min-w-0 flex-1 truncate text-foreground">{statusLabel}</span>
        {hasDetails && (
          <span className="flex items-center gap-1 text-muted-foreground">
            <span className="sr-only">
              {expanded ? t(keys.chat.tools.hide_details) : t(keys.chat.tools.show_details)}
            </span>
            {expanded ? (
              <ChevronDown className="size-3.5" aria-hidden="true" />
            ) : (
              <ChevronRight className="size-3.5" aria-hidden="true" />
            )}
          </span>
        )}
      </button>
      {expanded && hasDetails && (
        <div className="space-y-1.5 border-t px-2.5 py-2 font-mono text-[11px] text-muted-foreground">
          {toolCall.argsText && (
            <pre className="max-h-36 overflow-auto whitespace-pre-wrap break-all">
              {toolCall.argsText}
            </pre>
          )}
          {toolCall.result && (
            <pre className="max-h-36 overflow-auto whitespace-pre-wrap break-all border-t pt-1.5">
              {toolCall.result}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}
