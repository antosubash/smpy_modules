/** Shared frontend types for `@simple-module-py/chat`. */

export type ChatProviderInfo = {
  id: string;
  title: string;
};

export type ChatSuggestedPrompt = {
  id: string;
  provider_id: string;
  provider_title: string;
  label: string;
  prompt: string;
};

export type ChatContextData = {
  agent_id: string;
  drawer_enabled: boolean;
  ai_configured: boolean;
  providers: ChatProviderInfo[];
  suggested_prompts: ChatSuggestedPrompt[];
};

export type ThreadUsage = {
  input_tokens: number;
  output_tokens: number;
  requests: number;
};

export type ThreadSummary = {
  id: string;
  agent_id: string;
  scope_type: string | null;
  scope_id: string | null;
  title: string;
  status: string;
  usage: ThreadUsage;
  created_at: string;
  updated_at: string;
};

export type ThreadListResponse = {
  threads: ThreadSummary[];
};

export type PersistedMessagePart =
  | { type: 'text'; content: string }
  | { type: 'tool-call'; toolCallId: string; toolName: string; args?: unknown }
  | { type: 'tool-result'; toolCallId: string; toolName: string; content?: unknown }
  | { type: string; [key: string]: unknown };

export type PersistedMessage = {
  id: string;
  seq: number;
  run_id: string;
  role: 'user' | 'assistant' | 'tool' | string;
  content: string;
  parts?: PersistedMessagePart[];
  input_tokens?: number;
  output_tokens?: number;
  model_name?: string;
  created_at?: string;
};

export type PendingApprovalItem = {
  interruptId: string;
  toolCallId: string;
  toolName: string;
  args: Record<string, unknown>;
  runId: string;
  metadata?: Record<string, unknown>;
};

export type ThreadDetail = ThreadSummary & {
  messages: PersistedMessage[];
  pending_approvals: PendingApprovalItem[];
};

export type ThreadCancelResponse = {
  cancelled: boolean;
  local_signalled: boolean;
};

export type ToolCallStatus = 'running' | 'completed' | 'failed';

export type ToolCallActivity = {
  toolCallId: string;
  toolName: string;
  argsText: string;
  result?: string;
  status: ToolCallStatus;
};

export type ChatMessage = {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  toolCalls?: ToolCallActivity[];
  cancelled?: boolean;
};

export type ChatRequestMetadata = {
  current_path?: string;
  current_component?: string;
  locale?: string;
};

export type ChatSharedProp = {
  enabled: boolean;
  drawer_enabled: boolean;
};
