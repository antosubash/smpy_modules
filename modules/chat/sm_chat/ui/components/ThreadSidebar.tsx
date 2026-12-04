/** Thread history sidebar for the dedicated `/chat/` workspace page. */

import { Button } from '@simple-module-py/ui/components/ui/button';
import { MessageSquare, Plus, Trash2 } from 'lucide-react';

import { keys, useT } from '../utils/i18n';
import type { ThreadSummary } from '../utils/types';

export type ThreadSidebarProps = {
  threads: ThreadSummary[];
  loading: boolean;
  activeThreadId: string | null;
  onSelect: (threadId: string) => void;
  onNewChat: () => void;
  onDelete: (threadId: string) => void;
};

function formatShortDate(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return new Intl.DateTimeFormat(undefined, {
    month: 'short',
    day: 'numeric',
  }).format(date);
}

export function ThreadSidebar({
  threads,
  loading,
  activeThreadId,
  onSelect,
  onNewChat,
  onDelete,
}: ThreadSidebarProps) {
  const { t } = useT();

  return (
    <aside
      className="flex h-full w-64 shrink-0 flex-col border-r bg-muted/20"
      data-testid="chat-thread-sidebar"
    >
      <div className="flex items-center justify-between gap-2 border-b px-3 py-2.5">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
          {t(keys.chat.sidebar.title)}
        </h2>
        <Button type="button" size="xs" variant="outline" onClick={onNewChat}>
          <Plus className="mr-1 size-3.5" aria-hidden="true" />
          {t(keys.chat.sidebar.new_chat)}
        </Button>
      </div>

      <div className="flex-1 overflow-y-auto p-2">
        {loading && threads.length === 0 ? (
          <p className="px-2 py-4 text-xs text-muted-foreground">{t(keys.chat.sidebar.loading)}</p>
        ) : threads.length === 0 ? (
          <p className="px-2 py-4 text-xs text-muted-foreground">{t(keys.chat.sidebar.empty)}</p>
        ) : (
          <ul className="space-y-1">
            {threads.map((thread) => {
              const active = thread.id === activeThreadId;
              const title = thread.title.trim() || t(keys.chat.sidebar.untitled);
              const dateLabel = formatShortDate(thread.updated_at || thread.created_at);

              return (
                <li key={thread.id} className="group flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => onSelect(thread.id)}
                    aria-current={active ? 'true' : undefined}
                    className={`flex min-w-0 flex-1 items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs transition-colors ${
                      active
                        ? 'bg-accent font-medium text-accent-foreground'
                        : 'text-foreground hover:bg-muted'
                    }`}
                  >
                    <MessageSquare
                      className="size-3.5 shrink-0 text-muted-foreground"
                      aria-hidden="true"
                    />
                    <span className="min-w-0 flex-1 truncate">{title}</span>
                    {dateLabel && (
                      <span className="shrink-0 text-[10px] text-muted-foreground">
                        {dateLabel}
                      </span>
                    )}
                  </button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-xs"
                    aria-label={t(keys.chat.sidebar.delete)}
                    className="shrink-0 text-muted-foreground opacity-60 hover:text-destructive hover:opacity-100"
                    onClick={() => onDelete(thread.id)}
                  >
                    <Trash2 className="size-3.5" aria-hidden="true" />
                  </Button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </aside>
  );
}
