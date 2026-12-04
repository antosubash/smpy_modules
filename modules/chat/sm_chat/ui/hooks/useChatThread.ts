/** Manages chat threads, SSE streaming turns, cancellation, and HITL approvals. */

import type { ParsedAiError } from '@simple-module-py/ai';
import { useCallback, useEffect, useRef, useState } from 'react';

import {
  renameThread as apiRenameThread,
  cancelThread,
  createThread,
  deleteThread,
  getThread,
  listThreads,
} from '../utils/api';
import { keys } from '../utils/i18n';
import type {
  ChatMessage,
  ChatRequestMetadata,
  PendingApprovalItem,
  ThreadSummary,
} from '../utils/types';
import {
  buildResumePayload,
  deriveThreadTitle,
  mapPersistedMessages,
  nextId,
  reloadPendingApprovals,
  type StagedApprovalMap,
  stageApprovalDecision,
  toParsedError,
  type UseChatThreadOptions,
  type UseChatThreadResult,
} from './threadMapping';
import { useThreadStream } from './useThreadStream';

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
  const listGenRef = useRef(0);
  const refreshIdRef = useRef(0);
  const renameGenRef = useRef<Map<string, number>>(new Map());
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
    const refreshId = ++refreshIdRef.current;
    const gen = ++listGenRef.current;
    setThreadsLoading(true);
    try {
      const next = await listThreads(agentId);
      if (listGenRef.current !== gen) return;
      setThreads(next);
    } catch (err) {
      if (listGenRef.current !== gen) return;
      setError(toParsedError(err, keys.chat.errors.load_threads_failed));
    } finally {
      if (refreshIdRef.current === refreshId) setThreadsLoading(false);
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

  const runStream = useThreadStream({
    csrfToken,
    abortRef,
    setStreaming,
    setError,
    setMessages,
    setPendingApprovals,
    refreshThreads,
  });

  const sendMessage = useCallback(
    async (text: string, requestMetadata?: ChatRequestMetadata) => {
      const trimmed = text.trim();
      if (!trimmed || streaming) return;
      selectionGenRef.current += 1;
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

      const { remaining, ready } = stageApprovalDecision(
        stagedDecisionsRef.current,
        pendingApprovalsRef.current,
        approval,
        approved,
        denialReason,
      );
      setPendingApprovals(remaining);
      if (!ready) return;

      const gen = ++selectionGenRef.current;
      const assistantMsgId = nextId('assistant');
      setMessages((prev) => [...prev, { id: assistantMsgId, role: 'assistant', content: '' }]);

      const ok = await runStream(
        threadId,
        assistantMsgId,
        { resume: buildResumePayload(approval.runId, ready), requestMetadata },
        keys.chat.errors.approval_failed,
      );
      if (!ok && selectionGenRef.current === gen && activeThreadRef.current === threadId) {
        const restored = await reloadPendingApprovals(getThread, threadId, ready.batchItems);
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
        listGenRef.current += 1;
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

  const renameThread = useCallback(
    async (threadId: string, title: string) => {
      const trimmed = title.trim();
      if (!trimmed) return;
      const gen = (renameGenRef.current.get(threadId) ?? 0) + 1;
      renameGenRef.current.set(threadId, gen);
      try {
        const updated = await apiRenameThread(threadId, trimmed, csrfToken);
        if (renameGenRef.current.get(threadId) !== gen) return;
        listGenRef.current += 1;
        setThreads((prev) => prev.map((t) => (t.id === threadId ? updated : t)));
      } catch (err) {
        if (renameGenRef.current.get(threadId) !== gen) return;
        setError(toParsedError(err, keys.chat.errors.rename_failed));
      }
    },
    [csrfToken],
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
    renameThread,
    clearError,
  };
}
