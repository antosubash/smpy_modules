/** Internal streaming turn runner for `useChatThread`. */

import type { ParsedAiError } from '@simple-module-py/ai';
import { type Dispatch, type MutableRefObject, type SetStateAction, useCallback } from 'react';

import { parseApprovalEvent, type SseChunk, streamThreadTurn } from '../utils/sse';
import type { ChatMessage, PendingApprovalItem } from '../utils/types';
import {
  applyChunkToMessage,
  mergePendingApproval,
  parseRunErrorChunk,
  toParsedError,
} from './threadMapping';

type UseThreadStreamArgs = {
  csrfToken?: string;
  abortRef: MutableRefObject<AbortController | null>;
  setStreaming: Dispatch<SetStateAction<boolean>>;
  setError: Dispatch<SetStateAction<ParsedAiError | null>>;
  setMessages: Dispatch<SetStateAction<ChatMessage[]>>;
  setPendingApprovals: Dispatch<SetStateAction<PendingApprovalItem[]>>;
  refreshThreads: () => Promise<void>;
};

export function useThreadStream({
  csrfToken,
  abortRef,
  setStreaming,
  setError,
  setMessages,
  setPendingApprovals,
  refreshThreads,
}: UseThreadStreamArgs) {
  return useCallback(
    async (
      threadId: string,
      assistantMsgId: string,
      turn: Parameters<typeof streamThreadTurn>[1],
      fallbackErrorKey: string,
    ) => {
      const controller = new AbortController();
      abortRef.current = controller;
      setStreaming(true);
      setError(null);

      const handleChunk = (chunk: SseChunk) => {
        if (chunk.type === 'RUN_ERROR') {
          setError(parseRunErrorChunk(chunk.code, chunk.message));
          return;
        }
        const approval = parseApprovalEvent(chunk);
        if (approval) {
          setPendingApprovals((prev) => mergePendingApproval(prev, approval));
          return;
        }
        setMessages((prev) =>
          prev.map((m) => (m.id === assistantMsgId ? applyChunkToMessage(m, chunk) : m)),
        );
      };

      try {
        await streamThreadTurn(threadId, turn, {
          signal: controller.signal,
          csrfToken,
          onChunk: handleChunk,
        });
        await refreshThreads();
        return true;
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') {
          setMessages((prev) =>
            prev.map((m) => (m.id === assistantMsgId ? { ...m, cancelled: true } : m)),
          );
        } else {
          setError(toParsedError(err, fallbackErrorKey));
        }
        return false;
      } finally {
        if (abortRef.current === controller) {
          abortRef.current = null;
        }
        setStreaming(false);
      }
    },
    [abortRef, csrfToken, refreshThreads, setError, setMessages, setPendingApprovals, setStreaming],
  );
}
