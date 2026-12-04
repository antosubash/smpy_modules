/** Fetches `/api/chat/context` once when chat is enabled. */

import { useCallback, useEffect, useState } from 'react';

import { fetchChatContext } from '../utils/api';
import { keys, translate } from '../utils/i18n';
import type { ChatContextData } from '../utils/types';

export type UseChatContextResult = {
  context: ChatContextData | null;
  loading: boolean;
  error: string | null;
  reload: () => Promise<void>;
};

export function useChatContext(enabled = true): UseChatContextResult {
  const [context, setContext] = useState<ChatContextData | null>(null);
  const [loading, setLoading] = useState<boolean>(enabled);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    if (!enabled) return;
    setLoading(true);
    setError(null);
    try {
      const data = await fetchChatContext();
      setContext(data);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : translate(keys.chat.errors.load_context_failed),
      );
    } finally {
      setLoading(false);
    }
  }, [enabled]);

  useEffect(() => {
    if (!enabled) {
      setLoading(false);
      return;
    }
    void reload();
  }, [enabled, reload]);

  return { context, loading, error, reload };
}
