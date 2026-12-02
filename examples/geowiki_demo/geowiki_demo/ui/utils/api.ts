/** API & TanStack AI (AG-UI) SSE streaming client for GeoWiki Demo. */

export type ParcelStatus = 'open' | 'submitted' | 'accepted' | 'to_fix';

export interface Parcel {
  id: string;
  campaign_id: string;
  name: string;
  region: string;
  lat: number;
  lon: number;
  area_ha: number;
  land_cover: string;
  status: ParcelStatus;
  polygon: number[][];
  proposed_polygon: number[][] | null;
  notes: string;
  reviewer_notes: string;
  ndvi_mean: number;
  patch_ref: string;
}

export interface Campaign {
  id: string;
  title: string;
  region: string;
  classes: string[];
}

export interface QuickClassificationOut {
  parcel_id: string;
  tier: string;
  model_name: string;
  classification: {
    land_cover: string;
    confidence: number;
    rationale: string;
  };
}

export interface ThreadSummary {
  id: string;
  agent_id: string;
  title: string | null;
  status: string;
  scope_type: string | null;
  scope_id: string | null;
  turn_count: number;
  total_tokens: number;
}

export interface PendingApproval {
  runId: string;
  toolCallId: string;
  toolName: string;
  args: Record<string, unknown>;
  metadata?: Record<string, unknown>;
}

export interface AgUiChunk {
  type: string;
  [key: string]: unknown;
}

function headers(csrfToken: string): Record<string, string> {
  return {
    'Content-Type': 'application/json',
    'X-CSRF-Token': csrfToken,
  };
}

export async function fetchParcels(): Promise<{
  campaign: Campaign;
  parcels: Parcel[];
  ai_slots: Record<string, boolean>;
}> {
  const res = await fetch('/api/geowiki-demo/parcels', { credentials: 'same-origin' });
  if (!res.ok) throw new Error(`Failed to load parcels (${res.status})`);
  return res.json();
}

export async function resetParcels(csrfToken: string): Promise<Parcel[]> {
  const res = await fetch('/api/geowiki-demo/reset', {
    method: 'POST',
    credentials: 'same-origin',
    headers: headers(csrfToken),
  });
  if (!res.ok) throw new Error(`Reset failed (${res.status})`);
  const data = (await res.json()) as { parcels: Parcel[] };
  return data.parcels;
}

export async function quickClassifyParcel(
  parcelId: string,
  csrfToken: string,
): Promise<QuickClassificationOut> {
  const res = await fetch(`/api/geowiki-demo/parcels/${encodeURIComponent(parcelId)}/quick-classify`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: headers(csrfToken),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const msg =
      typeof body?.detail === 'object' ? body.detail.message : body?.detail || `HTTP ${res.status}`;
    throw new Error(String(msg));
  }
  return res.json();
}

export async function listThreads(agentId: string, campaignId: string): Promise<ThreadSummary[]> {
  const qs = new URLSearchParams({
    agent_id: agentId,
    scope_type: 'campaign',
    scope_id: campaignId,
  });
  const res = await fetch(`/api/ai/threads?${qs}`, { credentials: 'same-origin' });
  if (!res.ok) return [];
  const data = (await res.json()) as { threads: ThreadSummary[] };
  return data.threads;
}

export async function createThread(
  agentId: string,
  campaignId: string,
  title: string,
  csrfToken: string,
): Promise<ThreadSummary> {
  const res = await fetch('/api/ai/threads', {
    method: 'POST',
    credentials: 'same-origin',
    headers: headers(csrfToken),
    body: JSON.stringify({
      agent_id: agentId,
      scope_type: 'campaign',
      scope_id: campaignId,
      title,
    }),
  });
  if (!res.ok) throw new Error(`Create thread failed (${res.status})`);
  return res.json();
}

export async function deleteThread(threadId: string, csrfToken: string): Promise<void> {
  await fetch(`/api/ai/threads/${encodeURIComponent(threadId)}`, {
    method: 'DELETE',
    credentials: 'same-origin',
    headers: headers(csrfToken),
  });
}

export async function cancelThread(threadId: string, csrfToken: string): Promise<void> {
  await fetch(`/api/ai/threads/${encodeURIComponent(threadId)}/cancel`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: headers(csrfToken),
  });
}

export async function streamThreadTurn(
  threadId: string,
  payload: Record<string, unknown>,
  csrfToken: string,
  onChunk: (chunk: AgUiChunk) => void,
): Promise<void> {
  const res = await fetch(`/api/ai/threads/${encodeURIComponent(threadId)}/messages`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { ...headers(csrfToken), Accept: 'text/event-stream' },
    body: JSON.stringify(payload),
  });
  if (!res.ok || !res.body) {
    const body = await res.json().catch(() => ({}));
    throw new Error(String(body?.message || body?.detail || `HTTP ${res.status}`));
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx = buffer.indexOf('\n\n');
    while (idx !== -1) {
      const frame = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      for (const line of frame.split('\n')) {
        if (!line.startsWith('data: ')) continue;
        const raw = line.slice(6).trim();
        if (!raw || raw === '[DONE]') continue;
        try {
          onChunk(JSON.parse(raw) as AgUiChunk);
        } catch {
          // Ignore malformed keepalive frames.
        }
      }
      idx = buffer.indexOf('\n\n');
    }
  }
}
