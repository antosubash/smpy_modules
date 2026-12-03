/** Manages chat threads, SSE streaming turns, cancellation, and HITL approvals. */

import type { ParsedAiError } from '@simple-module-py/ai';
import { useCallback, useEffect, useRef, useState } from 'react';

import { cancelThread, createThread, deleteThread, getThread, listThreads } from '../utils/api';
import { keys } from '../utils/i18n';
import { parseApprovalEvent, type SseChunk, streamThreadTurn } from '../utils/sse';
import type {
  ChatMessage,
  ChatRequestMetadata,
  PendingApprovalItem,
  ThreadSummary,
} from '../utils/types';
import {
  applyChunkToMessage,
  buildResumePayload,
  deriveThreadTitle,
  mapPersistedMessages,
  mergePendingApproval,
  nextId,
  parseRunErrorChunk,
  reloadPendingApprovals,
  type StagedApprovalMap,
  stageApprovalDecision,
  toParsedError,
  type UseChatThreadOptions,
  type UseChatThreadResult,
} from './threadMapping';

export type { UseChatThreadOptions, UseChatThreadResult };

const DEFAULT_AGENT_ID = 'chat.assistant';

export function useChatThread(options: UseChatThreadOptions = {}): UseChatThreadResult {
  const {
    agentId = DEFAULT_AGENT_ID,
    enabled = true,
    csrfToken,
    initialThreadId = null,
    onThreadChange,
  } = options;

  const [threads, setThreads] = useState<ThreadSummary[]>([]);
  const [threadsLoading, setThreadsLoading] = useState(false);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(initialThreadId);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [pendingApprovals, setPendingApprovals] = useState<PendingApprovalItem[]>([]);
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState<ParsedAiError | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const activeThreadRef = useRef<string | null>(activeThreadId);
  activeThreadRef.current = activeThreadId;
  const pendingApprovalsRef = useRef<PendingApprovalItem[]>(pendingApprovals);
  pendingApprovalsRef.current = pendingApprovals;
  const selectionGenRef = useRef(0);
  const stagedDecisionsRef = useRef<StagedApprovalMap>({});

  const updateActiveThread = useCallback(
    (id: string | null) => {
      activeThreadRef.current = id;
      setActiveThreadId(id);
      onThreadChange?.(id);
    },
    [onThreadChange],
  );

  const refreshThreads = useCallback(async () => {
    if (!enabled) return;
    setThreadsLoading(true);
    try {
      setThreads(await listThreads(agentId));
    } catch (err) {
      setError(toParsedError(err, keys.chat.errors.load_threads_failed));
    } finally {
      setThreadsLoading(false);
    }
  }, [agentId, enabled]);

  const selectThread = useCallback(
    async (threadId: string) => {
      const gen = ++selectionGenRef.current;
      abortRef.current?.abort();
      stagedDecisionsRef.current = {};
      setError(null);
      setStreaming(false);
      updateActiveThread(threadId);
      try {
        const detail = await getThread(threadId);
        if (selectionGenRef.current !== gen) return;
        setMessages(mapPersistedMessages(detail.messages));
        setPendingApprovals(detail.pending_approvals ?? []);
      } catch (err) {
        if (selectionGenRef.current !== gen) return;
        setError(toParsedError(err, keys.chat.errors.load_threads_failed));
      }
    },
    [updateActiveThread],
  );

  useEffect(() => {
    if (!enabled) return;
    void refreshThreads();
    if (initialThreadId) {
      void selectThread(initialThreadId);
    }
    return () => {
      abortRef.current?.abort();
    };
  }, [enabled, initialThreadId, refreshThreads, selectThread]);

  const runStream = useCallback(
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
    [csrfToken, refreshThreads],
  );

  const sendMessage = useCallback(
    async (text: string, requestMetadata?: ChatRequestMetadata) => {
      const trimmed = text.trim();
      if (!trimmed || streaming) return;
      setError(null);

      let threadId = activeThreadRef.current;
      if (!threadId) {
        try {
          const created = await createThread(agentId, deriveThreadTitle(trimmed), csrfToken);
          threadId = created.id;
          updateActiveThread(threadId);
          setThreads((prev) => [created, ...prev]);
        } catch (err) {
          setError(toParsedError(err, keys.chat.errors.send_failed));
          return;
        }
      }

      const userMsgId = nextId('user');
      const assistantMsgId = nextId('assistant');
      setMessages((prev) => [
        ...prev,
        { id: userMsgId, role: 'user', content: trimmed },
        { id: assistantMsgId, role: 'assistant', content: '' },
      ]);

      await runStream(
        threadId,
        assistantMsgId,
        { content: trimmed, requestMetadata },
        keys.chat.errors.send_failed,
      );
    },
    [agentId, csrfToken, runStream, streaming, updateActiveThread],
  );

  const resumeApproval = useCallback(
    async (
      approval: PendingApprovalItem,
      approved: boolean,
      denialReason?: string,
      requestMetadata?: ChatRequestMetadata,
    ) => {
      const threadId = activeThreadRef.current;
      if (!threadId || streaming) return;

      const previousPending = pendingApprovalsRef.current;
      const { remaining, ready } = stageApprovalDecision(
        stagedDecisionsRef.current,
        previousPending,
        approval,
        approved,
        denialReason,
      );
      setPendingApprovals(remaining);
      if (!ready) return;

      const gen = selectionGenRef.current;
      const assistantMsgId = nextId('assistant');
      setMessages((prev) => [...prev, { id: assistantMsgId, role: 'assistant', content: '' }]);

      const ok = await runStream(
        threadId,
        assistantMsgId,
        { resume: buildResumePayload(approval.runId, ready), requestMetadata },
        keys.chat.errors.approval_failed,
      );
      if (!ok && selectionGenRef.current === gen && activeThreadRef.current === threadId) {
        const restored = await reloadPendingApprovals(getThread, threadId, previousPending);
        if (selectionGenRef.current === gen && activeThreadRef.current === threadId) {
          setPendingApprovals(restored);
        }
      }
    },
    [runStream, streaming],
  );

  const cancelRun = useCallback(async () => {
    abortRef.current?.abort();
    const threadId = activeThreadRef.current;
    if (!threadId) return;
    try {
      await cancelThread(threadId, csrfToken);
    } catch (err) {
      setError(toParsedError(err, keys.chat.errors.cancel_failed));
    }
  }, [csrfToken]);

  const startNewThread = useCallback(() => {
    selectionGenRef.current += 1;
    stagedDecisionsRef.current = {};
    abortRef.current?.abort();
    setStreaming(false);
    setMessages([]);
    setPendingApprovals([]);
    setError(null);
    updateActiveThread(null);
  }, [updateActiveThread]);

  const removeThread = useCallback(
    async (threadId: string) => {
      try {
        await deleteThread(threadId, csrfToken);
        setThreads((prev) => prev.filter((t) => t.id !== threadId));
        if (activeThreadRef.current === threadId) {
          startNewThread();
        }
      } catch (err) {
        setError(toParsedError(err, keys.chat.errors.delete_failed));
      }
    },
    [csrfToken, startNewThread],
  );

  const clearError = useCallback(() => setError(null), []);

  return {
    threads,
    threadsLoading,
    activeThreadId,
    messages,
    pendingApprovals,
    streaming,
    error,
    sendMessage,
    resumeApproval,
    cancelRun,
    selectThread,
    startNewThread,
    removeThread,
    clearError,
  };
}
