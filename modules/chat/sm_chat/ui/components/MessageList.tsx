/** Scrollable transcript of user/assistant messages, tool pills, and HITL cards. */

import { Button } from '@simple-module-py/ui/components/ui/button';
import { Bot, Check, Copy, Loader2, User } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';

import { keys, useT } from '../utils/i18n';
import { SafeMarkdown } from '../utils/markdown';
import type { ChatMessage, PendingApprovalItem } from '../utils/types';
import { ApprovalCard } from './ApprovalCard';
import { ToolCallPill } from './ToolCallPill';

export type MessageListProps = {
  messages: ChatMessage[];
  pendingApprovals: PendingApprovalItem[];
  streaming: boolean;
  onDecideApproval: (
    approval: PendingApprovalItem,
    approved: boolean,
    denialReason?: string,
  ) => void;
};

export function MessageList({
  messages,
  pendingApprovals,
  streaming,
  onDecideApproval,
}: MessageListProps) {
  const { t } = useT();
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const lastMessage = messages[messages.length - 1];
  const scrollDep = `${messages.length}:${lastMessage?.content.length ?? 0}:${pendingApprovals.length}`;

  // biome-ignore lint/correctness/useExhaustiveDependencies: scrollDep intentionally triggers auto-scroll on stream deltas
  useEffect(() => {
    bottomRef.current?.scrollIntoView?.({ block: 'end' });
  }, [scrollDep]);

  const handleCopy = async (msg: ChatMessage) => {
    try {
      await navigator.clipboard?.writeText(msg.content);
      setCopiedId(msg.id);
      setTimeout(() => setCopiedId((prev) => (prev === msg.id ? null : prev)), 1500);
    } catch {
      // Clipboard API unavailable in some non-secure contexts.
    }
  };

  return (
    <div className="flex-1 space-y-4 overflow-y-auto px-4 py-4" data-testid="chat-message-list">
      {messages.map((msg, index) => {
        const isUser = msg.role === 'user';
        const isLast = index === messages.length - 1;
        const isStreamingThis = streaming && !isUser && isLast;

        return (
          <div
            key={msg.id}
            className={`flex gap-3 ${isUser ? 'justify-end' : 'justify-start'}`}
            data-testid={`chat-message-${msg.role}`}
          >
            {!isUser && (
              <div className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full border bg-muted">
                <Bot className="size-4 text-muted-foreground" aria-hidden="true" />
              </div>
            )}
            <div className={`max-w-[85%] space-y-2 ${isUser ? 'items-end' : 'items-start'}`}>
              <div
                className={
                  isUser
                    ? 'rounded-2xl rounded-br-sm bg-primary px-3.5 py-2 text-sm text-primary-foreground whitespace-pre-wrap break-words'
                    : 'rounded-2xl rounded-bl-sm border bg-card px-3.5 py-2.5 text-card-foreground shadow-xs'
                }
              >
                {!isUser && msg.toolCalls && msg.toolCalls.length > 0 && (
                  <div className="mb-2 space-y-1.5">
                    {msg.toolCalls.map((tc) => (
                      <ToolCallPill key={tc.toolCallId} toolCall={tc} />
                    ))}
                  </div>
                )}

                {isUser ? (
                  msg.content
                ) : msg.content ? (
                  <SafeMarkdown content={msg.content} />
                ) : isStreamingThis ? (
                  <div className="flex items-center gap-2 text-xs text-muted-foreground">
                    <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                    <span>{t(keys.chat.messages.thinking)}</span>
                  </div>
                ) : null}

                {msg.cancelled && (
                  <p className="mt-1.5 text-xs italic text-muted-foreground">
                    {t(keys.chat.messages.cancelled)}
                  </p>
                )}
              </div>

              {!isUser && msg.content && !isStreamingThis && (
                <div className="flex items-center gap-1 px-1">
                  <Button
                    type="button"
                    variant="ghost"
                    size="xs"
                    className="h-6 px-1.5 text-[11px] text-muted-foreground"
                    onClick={() => void handleCopy(msg)}
                  >
                    {copiedId === msg.id ? (
                      <>
                        <Check className="mr-1 size-3" aria-hidden="true" />
                        {t(keys.chat.messages.copied)}
                      </>
                    ) : (
                      <>
                        <Copy className="mr-1 size-3" aria-hidden="true" />
                        {t(keys.chat.messages.copy)}
                      </>
                    )}
                  </Button>
                </div>
              )}
            </div>
            {isUser && (
              <div className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full bg-primary/10">
                <User className="size-4 text-primary" aria-hidden="true" />
              </div>
            )}
          </div>
        );
      })}

      {pendingApprovals.length > 0 && (
        <div className="space-y-3 pt-1">
          {pendingApprovals.map((approval) => (
            <ApprovalCard
              key={approval.interruptId}
              approval={approval}
              disabled={streaming}
              onDecide={onDecideApproval}
            />
          ))}
        </div>
      )}

      <div ref={bottomRef} />
    </div>
  );
}
