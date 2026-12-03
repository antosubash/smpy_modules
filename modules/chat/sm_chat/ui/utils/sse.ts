/** TanStack AI / AG-UI Server-Sent Events parser and streaming client. */

import { buildCsrfHeaders, parseResponseError } from './api';
import type { ChatRequestMetadata, PendingApprovalItem } from './types';

export type SseChunk =
  | { type: 'RUN_STARTED'; threadId: string; runId: string }
  | { type: 'TEXT_MESSAGE_START'; messageId: string; role?: string }
  | { type: 'TEXT_MESSAGE_CONTENT'; messageId: string; delta: string }
  | { type: 'TEXT_MESSAGE_END'; messageId: string }
  | {
      type: 'TOOL_CALL_START';
      toolCallId: string;
      toolCallName: string;
      parentMessageId?: string;
    }
  | { type: 'TOOL_CALL_ARGS'; toolCallId: string; delta: string }
  | { type: 'TOOL_CALL_END'; toolCallId: string }
  | { type: 'TOOL_CALL_RESULT'; messageId?: string; toolCallId: string; content: string }
  | { type: 'CUSTOM'; name: string; value?: unknown }
  | { type: 'RUN_FINISHED'; threadId?: string; runId?: string; finishReason?: string }
  | { type: 'RUN_ERROR'; code?: string; message: string };

export type ResumeTurnPayload = {
  runId: string;
  decisions: Record<string, boolean>;
  denialReasons?: Record<string, string>;
};

export type StreamTurnRequest =
  | {
      content: string;
      requestMetadata?: ChatRequestMetadata;
      resume?: undefined;
    }
  | {
      content?: undefined;
      requestMetadata?: ChatRequestMetadata;
      resume: ResumeTurnPayload;
    };

export type StreamTurnOptions = {
  signal?: AbortSignal;
  csrfToken?: string;
  onChunk: (chunk: SseChunk) => void;
};

/** Extract a typed `PendingApprovalItem` from a `CUSTOM` `tool-approval` event. */
export function parseApprovalEvent(chunk: SseChunk): PendingApprovalItem | null {
  if (chunk.type !== 'CUSTOM' || chunk.name !== 'tool-approval') return null;
  const val = chunk.value;
  if (!val || typeof val !== 'object') return null;
  const rec = val as Record<string, unknown>;
  const toolCallId = typeof rec.toolCallId === 'string' ? rec.toolCallId : '';
  const toolName = typeof rec.toolName === 'string' ? rec.toolName : '';
  const runId = typeof rec.runId === 'string' ? rec.runId : '';
  if (!toolCallId || !toolName || !runId) return null;
  const interruptId =
    typeof rec.interruptId === 'string' && rec.interruptId
      ? rec.interruptId
      : `${runId}:${toolCallId}`;
  const args =
    rec.args && typeof rec.args === 'object' && !Array.isArray(rec.args)
      ? (rec.args as Record<string, unknown>)
      : {};
  const metadata =
    rec.metadata && typeof rec.metadata === 'object' && !Array.isArray(rec.metadata)
      ? (rec.metadata as Record<string, unknown>)
      : undefined;
  return { interruptId, toolCallId, toolName, args, runId, metadata };
}

/**
 * Incrementally parse raw SSE text into `SseChunk` items, returning any
 * trailing incomplete line to buffer for the next chunk.
 */
export function consumeSseBuffer(
  buffer: string,
  onChunk: (chunk: SseChunk) => void,
  flush = false,
): string {
  const normalized = buffer.replace(/\r\n/g, '\n');
  const lines = normalized.split('\n');
  const remainder = flush ? '' : (lines.pop() ?? '');

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line || line.startsWith(':')) continue;
    if (!line.startsWith('data:')) continue;
    const payload = line.slice(5).trim();
    if (!payload || payload === '[DONE]') continue;
    try {
      const parsed = JSON.parse(payload) as { type?: unknown };
      if (parsed && typeof parsed.type === 'string') {
        onChunk(parsed as SseChunk);
      }
    } catch {
      // Ignore malformed SSE frames so one bad frame does not break the stream.
    }
  }
  return remainder;
}

function buildRequestBody(turn: StreamTurnRequest): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  if (turn.requestMetadata && Object.keys(turn.requestMetadata).length > 0) {
    body.request_metadata = turn.requestMetadata;
  }
  if (turn.resume) {
    const resumeBody: Record<string, unknown> = {
      runId: turn.resume.runId,
      decisions: turn.resume.decisions,
    };
    const reasons = turn.resume.denialReasons;
    if (reasons && Object.keys(reasons).length > 0) {
      resumeBody.denial_reasons = reasons;
    }
    body.resume = resumeBody;
  } else {
    body.content = turn.content;
  }
  return body;
}

/**
 * Send a chat turn or HITL approval resume to `POST /api/ai/threads/{id}/messages`
 * and stream parsed AG-UI SSE chunks to `options.onChunk`.
 */
export async function streamThreadTurn(
  threadId: string,
  turn: StreamTurnRequest,
  options: StreamTurnOptions,
): Promise<void> {
  const response = await fetch(`/api/ai/threads/${encodeURIComponent(threadId)}/messages`, {
    method: 'POST',
    credentials: 'same-origin',
    signal: options.signal,
    headers: {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
      ...buildCsrfHeaders('POST', options.csrfToken),
    },
    body: JSON.stringify(buildRequestBody(turn)),
  });

  if (!response.ok) {
    throw await parseResponseError(response);
  }

  if (!response.body) {
    const text = await response.text();
    consumeSseBuffer(text, options.onChunk, true);
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      buffer = consumeSseBuffer(buffer, options.onChunk, false);
    }
    buffer += decoder.decode();
    consumeSseBuffer(buffer, options.onChunk, true);
  } finally {
    reader.releaseLock();
  }
}
