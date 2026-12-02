import { Button } from '@simple-module-py/ui/components/ui/button';
import type { RefObject } from 'react';

import type { PendingApproval } from '../utils/api';
import { keys, useT } from '../utils/i18n';

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant' | 'event';
  text: string;
  tools?: string[];
}

interface ChatMessageListProps {
  messages: ChatMessage[];
  pendingApproval: PendingApproval | null;
  streaming: boolean;
  scrollRef: RefObject<HTMLDivElement | null>;
  onApproval: (approved: boolean) => void;
}

export function ChatMessageList({
  messages,
  pendingApproval,
  streaming,
  scrollRef,
  onApproval,
}: ChatMessageListProps) {
  const t = useT();

  return (
    <div ref={scrollRef} className="flex-1 space-y-2.5 overflow-y-auto p-3 text-sm">
      {messages.length === 0 && (
        <p className="text-xs text-muted-foreground">{t(keys.geowiki_demo.workspace.chat.empty)}</p>
      )}
      {messages.map((m) => (
        <div
          key={m.id}
          data-testid={`chat-msg-${m.role}`}
          className={
            m.role === 'user'
              ? 'ml-8 rounded-lg bg-primary px-3 py-2 text-primary-foreground'
              : m.role === 'event'
                ? 'rounded border border-dashed px-2.5 py-1 text-xs text-muted-foreground'
                : 'mr-6 rounded-lg border bg-muted/40 px-3 py-2'
          }
        >
          {m.tools && m.tools.length > 0 && (
            <div className="mb-1.5 flex flex-wrap gap-1">
              {m.tools.map((tool, idx) => (
                <span
                  key={`${tool}-${idx}`}
                  data-testid={`tool-chip-${tool}`}
                  className="rounded bg-sky-500/15 px-1.5 py-0.5 font-mono text-[11px] text-sky-700 dark:text-sky-300"
                >
                  tool: {tool}
                </span>
              ))}
            </div>
          )}
          <div className="whitespace-pre-wrap">{m.text || (streaming ? '…' : '')}</div>
        </div>
      ))}

      {pendingApproval && (
        <div
          data-testid="hitl-approval-card"
          className="rounded-lg border-2 border-amber-500 bg-amber-50 p-3 dark:bg-amber-950/40"
        >
          <p className="text-xs font-semibold text-amber-800 dark:text-amber-200">
            {t(keys.geowiki_demo.workspace.chat.approvalTitle)}
          </p>
          <p className="mt-1 font-mono text-xs">
            {pendingApproval.toolName}({JSON.stringify(pendingApproval.args)})
          </p>
          <div className="mt-2 flex gap-2">
            <Button
              type="button"
              size="sm"
              data-testid="hitl-approve-btn"
              onClick={() => onApproval(true)}
            >
              {t(keys.geowiki_demo.workspace.chat.approve)}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              data-testid="hitl-deny-btn"
              onClick={() => onApproval(false)}
            >
              {t(keys.geowiki_demo.workspace.chat.deny)}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
