/** Reusable chat workspace pane shared by `/chat/` and `<ChatDrawerHost />`. */

import { router } from '@inertiajs/react';
import { AiQuotaError, type ParsedAiError } from '@simple-module-py/ai';
import { Alert, AlertDescription, AlertTitle } from '@simple-module-py/ui/components/ui/alert';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { Textarea } from '@simple-module-py/ui/components/ui/textarea';
import { AlertTriangle, Bot, Send, Square } from 'lucide-react';
import type React from 'react';
import { useState } from 'react';

import { keys, useT } from '../utils/i18n';
import type {
  ChatContextData,
  ChatMessage,
  ChatRequestMetadata,
  PendingApprovalItem,
} from '../utils/types';
import { ChatExportActions } from './ChatExportActions';
import { MessageList } from './MessageList';
import { SuggestedPrompts } from './SuggestedPrompts';

export type ChatPanelProps = {
  context: ChatContextData | null;
  contextError?: string | null;
  messages: ChatMessage[];
  pendingApprovals: PendingApprovalItem[];
  streaming: boolean;
  error: ParsedAiError | null;
  compact?: boolean;
  threadTitle?: string;
  /** Optional inline heading content shown inside `<h2>` when the thread has no messages or pending approvals; falls back to `chat.empty.title`. */
  emptyTitle?: React.ReactNode;
  /** Optional description shown when the thread has no messages or pending approvals; falls back to `chat.empty.description`. */
  emptyDescription?: React.ReactNode;
  requestMetadata?: ChatRequestMetadata;
  onSendMessage: (text: string, requestMetadata?: ChatRequestMetadata) => void | Promise<void>;
  onDecideApproval: (
    approval: PendingApprovalItem,
    approved: boolean,
    denialReason?: string,
    requestMetadata?: ChatRequestMetadata,
  ) => void | Promise<void>;
  onCancel: () => void | Promise<void>;
  onClearError: () => void;
};

export function ChatPanel({
  context,
  contextError,
  messages,
  pendingApprovals,
  streaming,
  error,
  compact = false,
  threadTitle,
  emptyTitle,
  emptyDescription,
  requestMetadata,
  onSendMessage,
  onDecideApproval,
  onCancel,
  onClearError,
}: ChatPanelProps) {
  const { t } = useT();
  const [draft, setDraft] = useState('');

  const aiUnconfigured = context !== null && !context.ai_configured;
  const hasConversation = messages.length > 0 || pendingApprovals.length > 0;
  const canSend = draft.trim().length > 0 && !streaming && !aiUnconfigured;

  const submitDraft = () => {
    const text = draft.trim();
    if (!text || streaming || aiUnconfigured) return;
    setDraft('');
    void onSendMessage(text, requestMetadata);
  };

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    submitDraft();
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      submitDraft();
    }
  };

  const handleOpenAiSettings = (event: React.MouseEvent<HTMLAnchorElement>) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    router.visit('/admin/ai/');
  };

  return (
    <div
      className="flex min-h-0 flex-1 flex-col bg-background"
      data-testid="chat-panel"
      data-compact={compact ? 'true' : 'false'}
    >
      {aiUnconfigured && (
        <div className="border-b px-4 py-3">
          <Alert data-testid="chat-ai-unconfigured">
            <AlertTriangle className="size-4" aria-hidden="true" />
            <AlertTitle>{t(keys.chat.errors.not_configured_title)}</AlertTitle>
            <AlertDescription className="space-y-2">
              <p>{t(keys.chat.errors.not_configured_body)}</p>
              <a
                href="/admin/ai/"
                onClick={handleOpenAiSettings}
                className="inline-flex text-xs font-medium text-primary underline underline-offset-2"
              >
                {t(keys.chat.errors.open_ai_settings)}
              </a>
            </AlertDescription>
          </Alert>
        </div>
      )}

      {contextError && (
        <div className="border-b px-4 py-2">
          <Alert variant="destructive">
            <AlertDescription>{contextError}</AlertDescription>
          </Alert>
        </div>
      )}

      {error && (
        <div className="border-b px-4 py-2">
          <AiQuotaError
            error={
              error.isQuota
                ? {
                    status: 402,
                    body: {
                      detail: 'quota_exceeded',
                      meter: error.meter,
                      used: error.used,
                      limit: error.limit,
                      resets_at: error.resetsAt,
                    },
                  }
                : error.code !== 'unknown'
                  ? error.code
                  : error.message
            }
            onDismiss={onClearError}
            data-testid="chat-error-banner"
          />
        </div>
      )}

      {hasConversation ? (
        <>
          <ChatExportActions messages={messages} threadTitle={threadTitle} />
          <MessageList
            messages={messages}
            pendingApprovals={pendingApprovals}
            streaming={streaming}
            onDecideApproval={(approval, approved, reason) =>
              void onDecideApproval(approval, approved, reason, requestMetadata)
            }
          />
        </>
      ) : (
        <div
          className={`flex flex-1 flex-col items-center justify-center gap-5 overflow-y-auto px-6 text-center ${
            compact ? 'py-6' : 'py-12'
          }`}
          data-testid="chat-empty-state"
        >
          <div className="flex size-11 items-center justify-center rounded-full border bg-muted/60">
            <Bot className="size-5 text-primary" aria-hidden="true" />
          </div>
          <div className="max-w-md space-y-1.5">
            <h2 className="text-base font-semibold text-foreground">
              {emptyTitle ?? t(keys.chat.empty.title)}
            </h2>
            <div className="text-xs text-muted-foreground" data-testid="chat-empty-description">
              {emptyDescription ?? t(keys.chat.empty.description)}
            </div>
          </div>
          {context && (
            <div className="w-full max-w-lg">
              <SuggestedPrompts
                providers={context.providers}
                prompts={context.suggested_prompts}
                disabled={streaming || aiUnconfigured}
                onSelect={(prompt) => void onSendMessage(prompt, requestMetadata)}
              />
            </div>
          )}
        </div>
      )}

      <form onSubmit={handleSubmit} className="border-t bg-background px-4 py-3">
        <div className="flex items-end gap-2">
          <Textarea
            value={draft}
            disabled={aiUnconfigured}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={handleKeyDown}
            rows={compact ? 2 : 3}
            placeholder={t(keys.chat.composer.placeholder)}
            aria-label={t(keys.chat.composer.placeholder)}
            className="min-h-[44px] max-h-36 flex-1 resize-none text-sm"
            data-testid="chat-composer-input"
          />
          {streaming ? (
            <Button
              type="button"
              variant="destructive"
              size="sm"
              onClick={() => void onCancel()}
              data-testid="chat-stop-button"
            >
              <Square className="mr-1.5 size-3.5" aria-hidden="true" />
              {t(keys.chat.composer.stop)}
            </Button>
          ) : (
            <Button type="submit" size="sm" disabled={!canSend} data-testid="chat-send-button">
              <Send className="mr-1.5 size-3.5" aria-hidden="true" />
              {t(keys.chat.composer.send)}
            </Button>
          )}
        </div>
        {!compact && (
          <p className="mt-1.5 text-[11px] text-muted-foreground">{t(keys.chat.composer.hint)}</p>
        )}
      </form>
    </div>
  );
}
