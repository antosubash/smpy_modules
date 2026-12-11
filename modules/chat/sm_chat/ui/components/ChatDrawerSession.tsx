/**
 * Active authenticated session for `<ChatDrawerHost />`: floating trigger,
 * keyboard shortcut (`Ctrl/Cmd + Shift + K`), slide-over dialog, and `<ChatPanel />`.
 */

import { router } from '@inertiajs/react';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { cn } from '@simple-module-py/ui/lib/utils';
import { ExternalLink, MessageSquare, Plus, X } from 'lucide-react';
import type React from 'react';
import { useEffect, useMemo, useState } from 'react';

import { useChatContext } from '../hooks/useChatContext';
import { useChatThread } from '../hooks/useChatThread';
import { keys, useT } from '../utils/i18n';
import type { ChatRequestMetadata, ChatSharedProp } from '../utils/types';
import { ChatPanel } from './ChatPanel';

export type InertiaPageLike = {
  url: string;
  component?: string;
  props?: Record<string, unknown>;
};

export type DrawerPageState = {
  url: string;
  component?: string;
  chat?: ChatSharedProp;
  locale?: string;
  csrfToken?: string;
  principalKey: string;
  raw: InertiaPageLike;
};

function isChatRoute(url: string): boolean {
  const path = url.split('?')[0]?.split('#')[0] ?? '';
  return path === '/chat' || path.startsWith('/chat/');
}

export function ChatDrawerSession({
  page,
  hideOn,
  triggerClassName,
  emptyTitle,
  emptyDescription,
}: {
  page: DrawerPageState;
  hideOn?: (page: InertiaPageLike) => boolean;
  triggerClassName?: string;
  emptyTitle?: React.ReactNode;
  emptyDescription?: React.ReactNode;
}) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const [hasOpened, setHasOpened] = useState(false);

  const canShow =
    !isChatRoute(page.url) && page.raw.props?.chatTrigger !== false && !hideOn?.(page.raw);

  useEffect(() => {
    if (!canShow) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.shiftKey && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        setOpen((prev) => {
          const next = !prev;
          if (next) setHasOpened(true);
          return next;
        });
      } else if (event.key === 'Escape' && open) {
        event.preventDefault();
        setOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [canShow, open]);

  const active = canShow && hasOpened;
  const { context, error: contextError } = useChatContext(active);
  const thread = useChatThread({
    agentId: context?.agent_id,
    enabled: active,
    csrfToken: page.csrfToken,
  });

  const requestMetadata = useMemo<ChatRequestMetadata>(
    () => ({
      current_path: page.url,
      current_component: page.component,
      locale: page.locale,
    }),
    [page.url, page.component, page.locale],
  );

  if (!canShow) return null;

  const fullPageUrl = thread.activeThreadId
    ? `/chat/?thread=${encodeURIComponent(thread.activeThreadId)}`
    : '/chat/';

  const handleOpenFullPage = (event: React.MouseEvent<HTMLAnchorElement>) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    setOpen(false);
    router.visit(fullPageUrl);
  };

  return (
    <>
      {!open && (
        <Button
          type="button"
          size="lg"
          onClick={() => {
            setHasOpened(true);
            setOpen(true);
          }}
          aria-label={t(keys.chat.drawer.open)}
          title={t(keys.chat.drawer.shortcut_hint, { shortcut: 'Ctrl+Shift+K' })}
          className={cn('fixed right-5 bottom-5 z-40 rounded-full shadow-lg', triggerClassName)}
          data-testid="chat-drawer-trigger"
        >
          <MessageSquare className="mr-2 size-4" aria-hidden="true" />
          {t(keys.chat.drawer.title)}
        </Button>
      )}

      {open && (
        <div className="fixed inset-0 z-50 flex justify-end">
          <div
            className="fixed inset-0 bg-black/30 backdrop-blur-[1px]"
            aria-hidden="true"
            onClick={() => setOpen(false)}
          />
          <div
            role="dialog"
            aria-modal="true"
            aria-label={t(keys.chat.drawer.title)}
            className="relative z-10 flex h-full w-full max-w-md flex-col border-l bg-background shadow-2xl"
            data-testid="chat-drawer"
          >
            <header className="flex items-center justify-between gap-2 border-b px-4 py-3">
              <div className="flex items-center gap-2">
                <MessageSquare className="size-4 text-primary" aria-hidden="true" />
                <h2 className="text-sm font-semibold">{t(keys.chat.drawer.title)}</h2>
              </div>
              <div className="flex items-center gap-1">
                <Button
                  type="button"
                  variant="ghost"
                  size="xs"
                  onClick={thread.startNewThread}
                  title={t(keys.chat.sidebar.new_chat)}
                >
                  <Plus className="mr-1 size-3.5" aria-hidden="true" />
                  {t(keys.chat.sidebar.new_chat)}
                </Button>
                <a
                  href={fullPageUrl}
                  onClick={handleOpenFullPage}
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-muted-foreground hover:bg-accent hover:text-accent-foreground"
                  data-testid="chat-drawer-fullpage-link"
                >
                  <ExternalLink className="size-3.5" aria-hidden="true" />
                  <span>{t(keys.chat.drawer.open_full_page)}</span>
                </a>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-xs"
                  aria-label={t(keys.chat.drawer.close)}
                  onClick={() => setOpen(false)}
                >
                  <X className="size-4" aria-hidden="true" />
                </Button>
              </div>
            </header>

            <ChatPanel
              compact
              context={context}
              contextError={contextError}
              messages={thread.messages}
              pendingApprovals={thread.pendingApprovals}
              streaming={thread.streaming}
              error={thread.error}
              emptyTitle={emptyTitle}
              emptyDescription={emptyDescription}
              requestMetadata={requestMetadata}
              onSendMessage={thread.sendMessage}
              onDecideApproval={thread.resumeApproval}
              onCancel={thread.cancelRun}
              onClearError={thread.clearError}
            />
          </div>
        </div>
      )}
    </>
  );
}
