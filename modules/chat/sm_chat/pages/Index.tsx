/** Dedicated `/chat/` console workspace page. */

import { Head, usePage } from '@inertiajs/react';
import { AuthenticatedLayout } from '@simple-module-py/ui/layouts/AuthenticatedLayout';
import { useCallback, useMemo } from 'react';

import { ChatPanel } from '../ui/components/ChatPanel';
import { ThreadSidebar } from '../ui/components/ThreadSidebar';
import { useChatContext } from '../ui/hooks/useChatContext';
import { useChatThread } from '../ui/hooks/useChatThread';
import { keys, useT } from '../ui/utils/i18n';
import type { ChatRequestMetadata } from '../ui/utils/types';

function readInitialThreadId(): string | null {
  if (typeof window === 'undefined') return null;
  const params = new URLSearchParams(window.location.search);
  const value = params.get('thread')?.trim();
  return value || null;
}

function syncThreadQueryParam(threadId: string | null): void {
  if (typeof window === 'undefined') return;
  const url = new URL(window.location.href);
  if (threadId) {
    url.searchParams.set('thread', threadId);
  } else {
    url.searchParams.delete('thread');
  }
  window.history.replaceState(window.history.state, '', url.toString());
}

function ChatIndex() {
  const { t } = useT();
  const page = usePage();
  const props = page.props as { i18n?: { locale?: string }; csrfToken?: string };

  const initialThreadId = useMemo(readInitialThreadId, []);
  const handleThreadChange = useCallback((id: string | null) => {
    syncThreadQueryParam(id);
  }, []);

  const { context, error: contextError } = useChatContext(true);
  const thread = useChatThread({
    agentId: context?.agent_id,
    enabled: true,
    csrfToken: props.csrfToken,
    initialThreadId,
    onThreadChange: handleThreadChange,
  });

  const requestMetadata = useMemo<ChatRequestMetadata>(
    () => ({
      current_path: page.url,
      current_component: page.component,
      locale: props.i18n?.locale,
    }),
    [page.url, page.component, props.i18n?.locale],
  );

  const activeThreadTitle = useMemo(
    () => thread.threads.find((item) => item.id === thread.activeThreadId)?.title,
    [thread.threads, thread.activeThreadId],
  );

  return (
    <>
      <Head title={t(keys.chat.page.head_title)} />
      <div className="flex h-[calc(100vh-4rem)] flex-col">
        <div className="border-b px-6 py-3">
          <h1 className="text-lg font-semibold tracking-tight">{t(keys.chat.page.title)}</h1>
          <p className="text-xs text-muted-foreground">{t(keys.chat.page.subtitle)}</p>
        </div>

        <div className="flex min-h-0 flex-1 overflow-hidden">
          <div className="hidden md:flex">
            <ThreadSidebar
              threads={thread.threads}
              loading={thread.threadsLoading}
              activeThreadId={thread.activeThreadId}
              onSelect={(id) => void thread.selectThread(id)}
              onNewChat={thread.startNewThread}
              onDelete={(id) => void thread.removeThread(id)}
              onRename={(id, title) => void thread.renameThread(id, title)}
            />
          </div>

          <ChatPanel
            context={context}
            contextError={contextError}
            messages={thread.messages}
            pendingApprovals={thread.pendingApprovals}
            streaming={thread.streaming}
            error={thread.error}
            threadTitle={activeThreadTitle}
            requestMetadata={requestMetadata}
            onSendMessage={thread.sendMessage}
            onDecideApproval={thread.resumeApproval}
            onCancel={thread.cancelRun}
            onClearError={thread.clearError}
          />
        </div>
      </div>
    </>
  );
}

ChatIndex.layout = [AuthenticatedLayout];
export default ChatIndex;
