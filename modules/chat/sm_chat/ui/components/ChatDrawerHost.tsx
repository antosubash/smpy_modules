/**
 * Persistent floating slide-over assistant drawer mounted alongside Inertia `<App />`.
 *
 * Stays mounted across Inertia page navigations, tracks `current_path` and
 * `current_component`, hides on public pages and on `/chat`, and supports
 * `Ctrl/Cmd + Shift + K`.
 *
 * Per-page opt-out: a page prop `chatTrigger: false` or the host's `hideOn`
 * predicate (the same gate that hides the drawer on `/chat`). The trigger
 * position can be adjusted with `triggerClassName`.
 */

import { router } from '@inertiajs/react';
import type React from 'react';
import { useEffect, useState } from 'react';

import type { ChatSharedProp } from '../utils/types';
import { ChatDrawerSession, type DrawerPageState, type InertiaPageLike } from './ChatDrawerSession';

export type { InertiaPageLike };

export type ChatDrawerHostProps = {
  initialPage: InertiaPageLike;
  /** Return true to hide the trigger (and shortcut) on the given Inertia page. */
  hideOn?: (page: InertiaPageLike) => boolean;
  /** Extra classes merged over the default `fixed right-5 bottom-5 z-40` placement. */
  triggerClassName?: string;
  /** Optional inline heading content forwarded to `<ChatPanel />`. */
  emptyTitle?: React.ReactNode;
  /** Optional empty-state description forwarded to `<ChatPanel />`. */
  emptyDescription?: React.ReactNode;
};

function extractPrincipalKey(props: Record<string, unknown>, enabled: boolean): string {
  if (!enabled) return 'anon';
  const auth = props.auth as { user?: { id?: unknown; email?: unknown } } | undefined;
  const user = auth?.user;
  const userId = String(user?.id ?? user?.email ?? 'auth');
  const tenant = props.tenant as
    | { id?: unknown; slug?: unknown; active?: { id?: unknown; slug?: unknown } }
    | undefined;
  const tenantId = String(
    tenant?.active?.id ??
      tenant?.active?.slug ??
      tenant?.id ??
      tenant?.slug ??
      props.tenant_id ??
      'default',
  );
  return `${userId}:${tenantId}`;
}

function extractPageState(page: InertiaPageLike): DrawerPageState {
  const props = page.props ?? {};
  const rawChat = props.chat as Partial<ChatSharedProp> | undefined;
  const chat =
    rawChat && typeof rawChat.enabled === 'boolean'
      ? { enabled: rawChat.enabled, drawer_enabled: Boolean(rawChat.drawer_enabled) }
      : undefined;
  const i18n = props.i18n as { locale?: string } | undefined;
  const csrfToken = typeof props.csrfToken === 'string' ? props.csrfToken : undefined;
  return {
    url: page.url,
    component: page.component,
    chat,
    locale: i18n?.locale,
    csrfToken,
    principalKey: extractPrincipalKey(props, Boolean(chat?.enabled)),
    raw: page,
  };
}

export function ChatDrawerHost({
  initialPage,
  hideOn,
  triggerClassName,
  emptyTitle,
  emptyDescription,
}: ChatDrawerHostProps) {
  const [page, setPage] = useState<DrawerPageState>(() => extractPageState(initialPage));

  useEffect(() => {
    const onPage = (event: unknown) => {
      const next = (event as { detail?: { page?: InertiaPageLike } }).detail?.page;
      if (next) setPage(extractPageState(next));
    };
    const offSuccess = router.on('success', onPage);
    const offNavigate = router.on('navigate', onPage);
    return () => {
      if (typeof offSuccess === 'function') offSuccess();
      if (typeof offNavigate === 'function') offNavigate();
    };
  }, []);

  if (!page.chat?.enabled || !page.chat?.drawer_enabled) return null;
  return (
    <ChatDrawerSession
      key={page.principalKey}
      page={page}
      hideOn={hideOn}
      triggerClassName={triggerClassName}
      emptyTitle={emptyTitle}
      emptyDescription={emptyDescription}
    />
  );
}
