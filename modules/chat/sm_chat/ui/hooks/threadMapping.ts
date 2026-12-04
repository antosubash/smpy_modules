/** Pure state helpers for mapping persisted thread messages and SSE chunks. */

import { type ParsedAiError, parseAiError } from '@simple-module-py/ai';

import { ChatApiError } from '../utils/api';
import { translate } from '../utils/i18n';
import type { SseChunk } from '../utils/sse';
import type {
  ChatMessage,
  ChatRequestMetadata,
  PendingApprovalItem,
  PersistedMessage,
  ThreadSummary,
  ToolCallActivity,
} from '../utils/types';

export type UseChatThreadOptions = {
  agentId?: string;
  enabled?: boolean;
  csrfToken?: string;
  initialThreadId?: string | null;
  onThreadChange?: (threadId: string | null) => void;
};

export type UseChatThreadResult = {
  threads: ThreadSummary[];
  threadsLoading: boolean;
  activeThreadId: string | null;
  messages: ChatMessage[];
  pendingApprovals: PendingApprovalItem[];
  streaming: boolean;
  error: ParsedAiError | null;
  sendMessage: (text: string, requestMetadata?: ChatRequestMetadata) => Promise<void>;
  resumeApproval: (
    approval: PendingApprovalItem,
    approved: boolean,
    denialReason?: string,
    requestMetadata?: ChatRequestMetadata,
  ) => Promise<void>;
  cancelRun: () => Promise<void>;
  selectThread: (threadId: string) => Promise<void>;
  startNewThread: () => void;
  removeThread: (threadId: string) => Promise<void>;
  renameThread: (threadId: string, title: string) => Promise<void>;
  clearError: () => void;
};

export function nextId(prefix: string): string {
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

export function toParsedError(err: unknown, fallbackKey: string): ParsedAiError {
  if (err instanceof ChatApiError) return err.parsed;
  if (err instanceof Error && err.message) return parseAiError(err);
  return { code: 'unknown', message: translate(fallbackKey), isQuota: false };
}

export function parseRunErrorChunk(code: string | undefined, message: string): ParsedAiError {
  const parsed = parseAiError({ code, detail: code ?? message });
  return parsed.code === 'unknown' && message ? { ...parsed, message } : parsed;
}

export function deriveThreadTitle(prompt: string): string {
  const cleaned = prompt.replace(/\s+/g, ' ').trim();
  if (cleaned.length <= 80) return cleaned;
  return `${cleaned.slice(0, 77).trimEnd()}…`;
}

function serializeUnknown(value: unknown): string {
  if (value === undefined || value === null) return '';
  if (typeof value === 'string') return value;
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

/** Map `/api/ai/threads/{id}` persisted messages into UI `ChatMessage[]`. */
export function mapPersistedMessages(records: PersistedMessage[]): ChatMessage[] {
  const out: ChatMessage[] = [];
  const toolIndex = new Map<string, ToolCallActivity>();

  for (const rec of records) {
    if (rec.role === 'tool') {
      for (const part of rec.parts ?? []) {
        if (part.type === 'tool-result' && typeof part.toolCallId === 'string') {
          const existing = toolIndex.get(part.toolCallId);
          if (existing) {
            existing.result = serializeUnknown(part.content);
            existing.status = 'completed';
          }
        }
      }
      continue;
    }

    const role: 'user' | 'assistant' = rec.role === 'user' ? 'user' : 'assistant';
    const toolCalls: ToolCallActivity[] = [];
    for (const part of rec.parts ?? []) {
      if (part.type === 'tool-call' && typeof part.toolCallId === 'string') {
        const activity: ToolCallActivity = {
          toolCallId: part.toolCallId,
          toolName: typeof part.toolName === 'string' ? part.toolName : '',
          argsText: serializeUnknown(part.args),
          status: 'completed',
        };
        toolCalls.push(activity);
        toolIndex.set(part.toolCallId, activity);
      } else if (part.type === 'tool-result' && typeof part.toolCallId === 'string') {
        const existing = toolIndex.get(part.toolCallId);
        if (existing) {
          existing.result = serializeUnknown(part.content);
          existing.status = 'completed';
        }
      }
    }

    if (!rec.content && toolCalls.length === 0) continue;
    out.push({
      id: rec.id,
      role,
      content: rec.content,
      toolCalls: toolCalls.length > 0 ? toolCalls : undefined,
    });
  }
  return out;
}

/** Apply a single streaming SSE chunk to the active assistant message. */
export function applyChunkToMessage(msg: ChatMessage, chunk: SseChunk): ChatMessage {
  if (chunk.type === 'TEXT_MESSAGE_CONTENT') {
    return { ...msg, content: msg.content + chunk.delta };
  }
  if (chunk.type === 'TOOL_CALL_START') {
    const prev = msg.toolCalls ?? [];
    if (prev.some((tc) => tc.toolCallId === chunk.toolCallId)) return msg;
    return {
      ...msg,
      toolCalls: [
        ...prev,
        {
          toolCallId: chunk.toolCallId,
          toolName: chunk.toolCallName,
          argsText: '',
          status: 'running',
        },
      ],
    };
  }
  if (chunk.type === 'TOOL_CALL_ARGS') {
    const prev = msg.toolCalls ?? [];
    return {
      ...msg,
      toolCalls: prev.map((tc) =>
        tc.toolCallId === chunk.toolCallId ? { ...tc, argsText: tc.argsText + chunk.delta } : tc,
      ),
    };
  }
  if (chunk.type === 'TOOL_CALL_END') {
    const prev = msg.toolCalls ?? [];
    return {
      ...msg,
      toolCalls: prev.map((tc) =>
        tc.toolCallId === chunk.toolCallId && tc.status === 'running'
          ? { ...tc, status: 'completed' }
          : tc,
      ),
    };
  }
  if (chunk.type === 'TOOL_CALL_RESULT') {
    const prev = msg.toolCalls ?? [];
    return {
      ...msg,
      toolCalls: prev.map((tc) =>
        tc.toolCallId === chunk.toolCallId
          ? { ...tc, result: chunk.content, status: 'completed' }
          : tc,
      ),
    };
  }
  return msg;
}

export type StagedApprovalEntry = {
  decisions: Record<string, boolean>;
  denialReasons: Record<string, string>;
  batchItems: PendingApprovalItem[];
};

export type StagedApprovalMap = Record<string, StagedApprovalEntry>;

/**
 * Record one tool approval decision and return the remaining pending items plus
 * the complete resume batch once every pending tool for `approval.runId` is decided.
 */
export function stageApprovalDecision(
  staged: StagedApprovalMap,
  pending: PendingApprovalItem[],
  approval: PendingApprovalItem,
  approved: boolean,
  denialReason?: string,
): { remaining: PendingApprovalItem[]; ready?: StagedApprovalEntry } {
  const entry = staged[approval.runId] ?? {
    decisions: {},
    denialReasons: {},
    batchItems: pending.filter((item) => item.runId === approval.runId),
  };
  entry.decisions[approval.toolCallId] = approved;
  const trimmed = denialReason?.trim();
  if (!approved && trimmed) entry.denialReasons[approval.toolCallId] = trimmed;
  staged[approval.runId] = entry;

  const remaining = pending.filter((item) => item.toolCallId !== approval.toolCallId);
  if (remaining.some((item) => item.runId === approval.runId)) {
    return { remaining };
  }
  delete staged[approval.runId];
  return { remaining, ready: entry };
}

export function mergePendingApproval(
  prev: PendingApprovalItem[],
  approval: PendingApprovalItem,
): PendingApprovalItem[] {
  return prev.some((item) => item.toolCallId === approval.toolCallId) ? prev : [...prev, approval];
}

export function buildResumePayload(runId: string, ready: StagedApprovalEntry) {
  return {
    runId,
    decisions: ready.decisions,
    denialReasons: Object.keys(ready.denialReasons).length > 0 ? ready.denialReasons : undefined,
  };
}

export async function reloadPendingApprovals(
  loadThread: (id: string) => Promise<{ pending_approvals?: PendingApprovalItem[] }>,
  threadId: string,
  fallback: PendingApprovalItem[],
): Promise<PendingApprovalItem[]> {
  try {
    const detail = await loadThread(threadId);
    return detail.pending_approvals ?? [];
  } catch {
    return fallback;
  }
}
