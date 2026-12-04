import { afterEach, describe, expect, it, vi } from 'vitest';

import { buildResumePayload, stageApprovalDecision } from '../hooks/threadMapping';
import { ChatApiError } from './api';
import { consumeSseBuffer, parseApprovalEvent, type SseChunk, streamThreadTurn } from './sse';

function makeStreamResponse(chunks: string[], status = 200): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const text of chunks) {
        controller.enqueue(encoder.encode(text));
      }
      controller.close();
    },
  });
  return new Response(stream, {
    status,
    headers: { 'Content-Type': 'text/event-stream' },
  });
}

describe('SSE parser & streaming client', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('parses multi-chunk SSE streams across chunk boundaries', async () => {
    const events: SseChunk[] = [];
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(
        makeStreamResponse([
          ': ping\n\ndata: {"type":"TEXT_MESSAGE_START","messageId":"m1"}\n\n',
          'data: {"type":"TEXT_MESSAGE_CON',
          'TENT","messageId":"m1","delta":"Hello "}\n\n',
          'data: {"type":"TOOL_CALL_START","toolCallId":"tc1","toolCallName":"news__list_articles"}\n\n',
          'data: {"type":"TOOL_CALL_ARGS","toolCallId":"tc1","delta":"{\\"limit\\":5}"}\n\n',
          'data: {"type":"TOOL_CALL_END","toolCallId":"tc1"}\n\n',
          'data: {"type":"TEXT_MESSAGE_CONTENT","messageId":"m1","delta":"world"}\n\n',
          'data: {"type":"RUN_FINISHED","threadId":"t1","runId":"r1","finishReason":"stop"}\n\n',
        ]),
      );

    await streamThreadTurn(
      't1',
      { content: 'Hi', requestMetadata: { current_path: '/news/' } },
      { csrfToken: 'csrf-123', onChunk: (c) => events.push(c) },
    );

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/ai/threads/t1/messages');
    expect(init?.method).toBe('POST');
    const headers = init?.headers as Record<string, string> | undefined;
    expect(headers?.['X-CSRF-Token']).toBe('csrf-123');
    expect(JSON.parse(String(init?.body))).toEqual({
      content: 'Hi',
      request_metadata: { current_path: '/news/' },
    });

    expect(events.map((e) => e.type)).toEqual([
      'TEXT_MESSAGE_START',
      'TEXT_MESSAGE_CONTENT',
      'TOOL_CALL_START',
      'TOOL_CALL_ARGS',
      'TOOL_CALL_END',
      'TEXT_MESSAGE_CONTENT',
      'RUN_FINISHED',
    ]);
  });

  it('parses CUSTOM tool-approval events and sends resume payload', async () => {
    const events: SseChunk[] = [];
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(
        makeStreamResponse([
          'data: {"type":"CUSTOM","name":"tool-approval","value":{"interruptId":"r1:tc2","toolCallId":"tc2","toolName":"pagebuilder__create_draft_page","args":{"title":"About"},"runId":"r1"}}\n\n',
          'data: {"type":"RUN_ERROR","code":"ai_error","message":"Upstream error"}\n\n',
        ]),
      );

    await streamThreadTurn(
      't1',
      {
        resume: {
          runId: 'r1',
          decisions: { tc1: true, tc2: false },
          denialReasons: { tc2: 'Wrong title' },
        },
      },
      { onChunk: (c) => events.push(c) },
    );

    const [, init] = fetchMock.mock.calls[0];
    expect(JSON.parse(String(init?.body))).toEqual({
      resume: {
        runId: 'r1',
        decisions: { tc1: true, tc2: false },
        denial_reasons: { tc2: 'Wrong title' },
      },
    });

    const staged = {};
    const pending = [
      {
        interruptId: 'r1:tc1',
        toolCallId: 'tc1',
        toolName: 'news__create_draft',
        args: {},
        runId: 'r1',
      },
      {
        interruptId: 'r1:tc2',
        toolCallId: 'tc2',
        toolName: 'pagebuilder__create_draft',
        args: {},
        runId: 'r1',
      },
    ];
    const step1 = stageApprovalDecision(staged, pending, pending[0], true);
    expect(step1.ready).toBeUndefined();
    expect(step1.remaining).toHaveLength(1);
    const step2 = stageApprovalDecision(staged, step1.remaining, pending[1], false, 'Wrong title');
    expect(step2.remaining).toHaveLength(0);
    expect(step2.ready && buildResumePayload('r1', step2.ready)).toEqual({
      runId: 'r1',
      decisions: { tc1: true, tc2: false },
      denialReasons: { tc2: 'Wrong title' },
    });

    const approval = parseApprovalEvent(events[0]);
    expect(approval).toEqual({
      interruptId: 'r1:tc2',
      toolCallId: 'tc2',
      toolName: 'pagebuilder__create_draft_page',
      args: { title: 'About' },
      runId: 'r1',
      metadata: undefined,
    });
    expect(events[1]).toMatchObject({ type: 'RUN_ERROR', code: 'ai_error' });
  });

  it('throws ChatApiError with parsed quota details on HTTP 402', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: 'quota_exceeded',
          meter: 'ai.requests',
          limit: 5,
          used: 5,
          requested: 1,
          resets_at: null,
        }),
        { status: 402, headers: { 'Content-Type': 'application/json' } },
      ),
    );

    let caught: unknown;
    try {
      await streamThreadTurn('t1', { content: 'Hi' }, { onChunk: () => {} });
    } catch (err) {
      caught = err;
    }

    expect(caught).toBeInstanceOf(ChatApiError);
    const apiErr = caught as ChatApiError;
    expect(apiErr.status).toBe(402);
    expect(apiErr.parsed.isQuota).toBe(true);
    expect(apiErr.parsed.code).toBe('quota_exceeded');
    expect(apiErr.parsed.limit).toBe(5);
  });

  it('ignores malformed lines and keepalive comments in consumeSseBuffer', () => {
    const out: SseChunk[] = [];
    const rem = consumeSseBuffer(
      ': keepalive\ndata: {bad json}\ndata: [DONE]\ndata: {"type":"RUN_FINISHED"}\npartial',
      (c) => out.push(c),
    );
    expect(rem).toBe('partial');
    expect(out).toEqual([{ type: 'RUN_FINISHED' }]);
  });
});
