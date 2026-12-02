import { Button } from '@simple-module-py/ui/components/ui/button';
import { useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';

import {
  type AgUiChunk,
  cancelThread,
  createThread,
  deleteThread,
  listThreads,
  type Parcel,
  type PendingApproval,
  streamThreadTurn,
  type ThreadSummary,
} from '../utils/api';
import { keys, useT } from '../utils/i18n';
import { type ChatMessage, ChatMessageList } from './ChatMessageList';

interface ChatPanelProps {
  agentId: string;
  campaignId: string;
  csrfToken: string;
  selectedParcel: Parcel | null;
  onMapHighlight: (parcelId: string) => void;
  onMapProposal: (proposal: { parcelId: string; polygon: number[][]; rationale: string }) => void;
  onParcelUpdated: (parcel: Parcel) => void;
}

export function ChatPanel({
  agentId,
  campaignId,
  csrfToken,
  selectedParcel,
  onMapHighlight,
  onMapProposal,
  onParcelUpdated,
}: ChatPanelProps) {
  const t = useT();
  const [threads, setThreads] = useState<ThreadSummary[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [attachPatch, setAttachPatch] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const [pendingApproval, setPendingApproval] = useState<PendingApproval | null>(null);
  const [tokenCount, setTokenCount] = useState(0);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    listThreads(agentId, campaignId)
      .then((rows) => {
        setThreads(rows);
        if (rows[0]) setActiveThreadId(rows[0].id);
      })
      .catch(() => {});
  }, [agentId, campaignId]);

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages, pendingApproval]);

  const ensureThread = async (): Promise<string> => {
    if (activeThreadId) return activeThreadId;
    const created = await createThread(agentId, campaignId, `GeoWiki ${campaignId}`, csrfToken);
    setThreads((prev) => [created, ...prev]);
    setActiveThreadId(created.id);
    return created.id;
  };

  const handleNewThread = async () => {
    try {
      const created = await createThread(
        agentId,
        campaignId,
        `GeoWiki ${new Date().toLocaleTimeString()}`,
        csrfToken,
      );
      setThreads((prev) => [created, ...prev]);
      setActiveThreadId(created.id);
      setMessages([]);
      setPendingApproval(null);
      setTokenCount(0);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to create thread');
    }
  };

  const handleDeleteThread = async () => {
    if (!activeThreadId) return;
    await deleteThread(activeThreadId, csrfToken);
    const next = threads.filter((item) => item.id !== activeThreadId);
    setThreads(next);
    setActiveThreadId(next[0]?.id ?? null);
    setMessages([]);
    setPendingApproval(null);
  };

  const handleCustomChunk = (name: string, val: Record<string, unknown>) => {
    if (name === 'map.highlight' && typeof val.parcelId === 'string') {
      onMapHighlight(val.parcelId);
    } else if (
      name === 'map.proposal' &&
      typeof val.parcelId === 'string' &&
      Array.isArray(val.polygon)
    ) {
      onMapProposal({
        parcelId: val.parcelId,
        polygon: val.polygon as number[][],
        rationale: String(val.rationale ?? ''),
      });
    } else if (name === 'parcel.updated' && val.parcel) {
      onParcelUpdated(val.parcel as Parcel);
    } else if (name === 'tool-approval') {
      setPendingApproval({
        runId: String(val.runId ?? ''),
        toolCallId: String(val.toolCallId ?? ''),
        toolName: String(val.toolName ?? ''),
        args: (val.args as Record<string, unknown>) ?? {},
        metadata: (val.metadata as Record<string, unknown>) ?? undefined,
      });
    }
  };

  const runStream = async (threadId: string, payload: Record<string, unknown>) => {
    const assistantMsgId = `a-${Date.now()}`;
    setMessages((prev) => [...prev, { id: assistantMsgId, role: 'assistant', text: '', tools: [] }]);
    setStreaming(true);
    try {
      await streamThreadTurn(threadId, payload, csrfToken, (chunk: AgUiChunk) => {
        if (chunk.type === 'TEXT_MESSAGE_CONTENT' && typeof chunk.delta === 'string') {
          setMessages((prev) =>
            prev.map((m) => (m.id === assistantMsgId ? { ...m, text: m.text + chunk.delta } : m)),
          );
        } else if (chunk.type === 'TOOL_CALL_START' && typeof chunk.toolName === 'string') {
          const toolName = chunk.toolName;
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantMsgId ? { ...m, tools: [...(m.tools ?? []), toolName] } : m,
            ),
          );
        } else if (chunk.type === 'CUSTOM' && typeof chunk.name === 'string') {
          handleCustomChunk(chunk.name, (chunk.value ?? {}) as Record<string, unknown>);
        } else if (chunk.type === 'RUN_FINISHED') {
          const usage = chunk.usage as { promptTokens?: number; completionTokens?: number } | undefined;
          const total = (usage?.promptTokens ?? 0) + (usage?.completionTokens ?? 0);
          if (total > 0) setTokenCount((prev) => prev + total);
        } else if (chunk.type === 'RUN_ERROR') {
          toast.error(String(chunk.message || 'Agent run failed'));
        }
      });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Streaming failed');
    } finally {
      setStreaming(false);
    }
  };

  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault();
    const text = input.trim();
    if (!text || streaming) return;
    setInput('');
    setMessages((prev) => [...prev, { id: `u-${Date.now()}`, role: 'user', text }]);
    try {
      const threadId = await ensureThread();
      const payload: Record<string, unknown> = {
        content: text,
        request_metadata: selectedParcel ? { active_parcel_id: selectedParcel.id } : {},
      };
      if (attachPatch && selectedParcel) {
        payload.attachments = [{ type: 'ref', ref: selectedParcel.patch_ref }];
        setAttachPatch(false);
      }
      await runStream(threadId, payload);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to send');
    }
  };

  const handleApproval = async (approved: boolean) => {
    if (!activeThreadId || !pendingApproval || streaming) return;
    const target = pendingApproval;
    setPendingApproval(null);
    setMessages((prev) => [
      ...prev,
      { id: `ev-${Date.now()}`, role: 'event', text: `${approved ? 'Approved' : 'Denied'} ${target.toolName}` },
    ]);
    await runStream(activeThreadId, {
      resume: {
        runId: target.runId,
        toolCallId: target.toolCallId,
        approved,
        ...(approved ? {} : { reason: 'Denied by reviewer in GeoWiki Demo' }),
      },
      request_metadata: selectedParcel ? { active_parcel_id: selectedParcel.id } : {},
    });
  };

  return (
    <div className="flex h-[560px] flex-col rounded-lg border bg-card">
      <div className="flex items-center justify-between gap-2 border-b px-3 py-2">
        <div className="flex items-center gap-2">
          <h3 className="text-sm font-semibold">{t(keys.geowiki_demo.workspace.chat.heading)}</h3>
          {tokenCount > 0 && (
            <span className="rounded bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">
              {tokenCount} {t(keys.geowiki_demo.workspace.chat.tokens)}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          {threads.length > 0 && (
            <select
              aria-label="Select thread"
              className="rounded border bg-background px-2 py-1 text-xs"
              value={activeThreadId ?? ''}
              onChange={(e) => {
                setActiveThreadId(e.target.value || null);
                setMessages([]);
                setPendingApproval(null);
              }}
            >
              {threads.map((th) => (
                <option key={th.id} value={th.id}>
                  {th.title || th.id.slice(0, 8)}
                </option>
              ))}
            </select>
          )}
          <Button type="button" size="sm" variant="outline" onClick={handleNewThread}>
            {t(keys.geowiki_demo.workspace.chat.newThread)}
          </Button>
          {activeThreadId && (
            <Button type="button" size="sm" variant="ghost" onClick={handleDeleteThread}>
              {t(keys.geowiki_demo.workspace.chat.deleteThread)}
            </Button>
          )}
        </div>
      </div>

      <ChatMessageList
        messages={messages}
        pendingApproval={pendingApproval}
        streaming={streaming}
        scrollRef={scrollRef}
        onApproval={handleApproval}
      />

      <form onSubmit={handleSend} className="space-y-2 border-t p-2.5">
        {selectedParcel && (
          <label className="flex items-center gap-2 text-xs text-muted-foreground">
            <input
              type="checkbox"
              checked={attachPatch}
              onChange={(e) => setAttachPatch(e.target.checked)}
            />
            {t(keys.geowiki_demo.workspace.attachPatch)} ({selectedParcel.patch_ref})
          </label>
        )}
        <div className="flex gap-2">
          <input
            type="text"
            data-testid="geowiki-chat-input"
            className="flex-1 rounded-md border bg-background px-3 py-1.5 text-sm"
            placeholder={t(keys.geowiki_demo.workspace.chat.placeholder)}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={streaming}
          />
          {streaming && activeThreadId ? (
            <Button
              type="button"
              variant="destructive"
              size="sm"
              onClick={() => cancelThread(activeThreadId, csrfToken)}
            >
              {t(keys.geowiki_demo.workspace.chat.cancel)}
            </Button>
          ) : (
            <Button type="submit" size="sm" data-testid="geowiki-chat-send" disabled={!input.trim()}>
              {t(keys.geowiki_demo.workspace.chat.send)}
            </Button>
          )}
        </div>
      </form>
    </div>
  );
}
