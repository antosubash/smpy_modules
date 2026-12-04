/** Thread history sidebar for the dedicated `/chat/` workspace page. */

import { Button } from '@simple-module-py/ui/components/ui/button';
import { MessageSquare, Pencil, Plus, Search, Trash2, X } from 'lucide-react';
import { useMemo, useRef, useState } from 'react';

import { keys, useT } from '../utils/i18n';
import type { ThreadSummary } from '../utils/types';

export type ThreadSidebarProps = {
  threads: ThreadSummary[];
  loading: boolean;
  activeThreadId: string | null;
  onSelect: (threadId: string) => void;
  onNewChat: () => void;
  onDelete: (threadId: string) => void;
  onRename?: (threadId: string, title: string) => void | Promise<void>;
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
  onRename,
}: ThreadSidebarProps) {
  const { t } = useT();
  const [query, setQuery] = useState('');
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingValue, setEditingValue] = useState('');
  const cancelRenameRef = useRef(false);

  const untitledLabel = t(keys.chat.sidebar.untitled);
  const trimmedQuery = query.trim().toLowerCase();
  const visibleThreads = useMemo(() => {
    if (!trimmedQuery) return threads;
    return threads.filter((thread) => {
      const label = (thread.title.trim() || untitledLabel).toLowerCase();
      return label.includes(trimmedQuery);
    });
  }, [threads, trimmedQuery, untitledLabel]);

  const startRename = (thread: ThreadSummary) => {
    cancelRenameRef.current = false;
    setEditingId(thread.id);
    setEditingValue(thread.title.trim());
  };

  const commitRename = (thread: ThreadSummary) => {
    if (cancelRenameRef.current) {
      cancelRenameRef.current = false;
      setEditingId(null);
      return;
    }
    const nextTitle = editingValue.trim();
    setEditingId(null);
    if (nextTitle && nextTitle !== thread.title.trim()) {
      void onRename?.(thread.id, nextTitle);
    }
  };

  const cancelRename = () => {
    cancelRenameRef.current = true;
    setEditingId(null);
  };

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

      <div className="border-b px-2.5 py-2">
        <div className="relative flex items-center">
          <Search
            className="pointer-events-none absolute left-2 size-3.5 text-muted-foreground"
            aria-hidden="true"
          />
          <input
            type="text"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={t(keys.chat.sidebar.search_placeholder)}
            aria-label={t(keys.chat.sidebar.search_placeholder)}
            data-testid="chat-thread-filter"
            className="h-7 w-full rounded-md border bg-background pl-7 pr-7 text-xs placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery('')}
              aria-label={t(keys.chat.sidebar.clear_search)}
              data-testid="chat-thread-filter-clear"
              className="absolute right-1.5 rounded p-0.5 text-muted-foreground hover:text-foreground"
            >
              <X className="size-3" aria-hidden="true" />
            </button>
          )}
        </div>
      </div>

      <div className="flex-1 overflow-y-auto p-2">
        {loading && threads.length === 0 ? (
          <p className="px-2 py-4 text-xs text-muted-foreground">{t(keys.chat.sidebar.loading)}</p>
        ) : threads.length === 0 ? (
          <p className="px-2 py-4 text-xs text-muted-foreground">{t(keys.chat.sidebar.empty)}</p>
        ) : visibleThreads.length === 0 ? (
          <p
            className="px-2 py-4 text-xs text-muted-foreground"
            data-testid="chat-thread-no-matches"
          >
            {t(keys.chat.sidebar.no_matches)}
          </p>
        ) : (
          <ul className="space-y-1">
            {visibleThreads.map((thread) => {
              const active = thread.id === activeThreadId;
              const title = thread.title.trim() || untitledLabel;
              const dateLabel = formatShortDate(thread.updated_at || thread.created_at);
              const isEditing = editingId === thread.id;

              return (
                <li key={thread.id} className="group flex items-center gap-1">
                  {isEditing ? (
                    <input
                      type="text"
                      value={editingValue}
                      onChange={(event) => setEditingValue(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === 'Enter') {
                          event.preventDefault();
                          commitRename(thread);
                        } else if (event.key === 'Escape') {
                          event.preventDefault();
                          cancelRename();
                        }
                      }}
                      onBlur={() => commitRename(thread)}
                      placeholder={t(keys.chat.sidebar.rename_placeholder)}
                      aria-label={t(keys.chat.sidebar.rename_placeholder)}
                      data-testid="chat-thread-rename-input"
                      // biome-ignore lint/a11y/noAutofocus: focus inline rename input on edit trigger
                      autoFocus
                      className="h-7 min-w-0 flex-1 rounded-md border bg-background px-2 text-xs focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                    />
                  ) : (
                    <>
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
                      {onRename && (
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon-xs"
                          aria-label={t(keys.chat.sidebar.rename)}
                          data-testid="chat-thread-rename-btn"
                          className="shrink-0 text-muted-foreground opacity-60 hover:text-foreground hover:opacity-100"
                          onClick={() => startRename(thread)}
                        >
                          <Pencil className="size-3.5" aria-hidden="true" />
                        </Button>
                      )}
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
                    </>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </aside>
  );
}
