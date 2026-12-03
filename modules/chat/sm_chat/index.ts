/**
 * Public frontend exports of `@simple-module-py/chat`.
 *
 * Host apps mount `<ChatDrawerHost initialPage={props.initialPage} />`
 * alongside Inertia's `<App />`, or embed `<ChatPanel />` directly.
 */

export type { ChatDrawerHostProps, InertiaPageLike } from './ui/components/ChatDrawerHost';
export { ChatDrawerHost } from './ui/components/ChatDrawerHost';
export type { ChatPanelProps } from './ui/components/ChatPanel';
export { ChatPanel } from './ui/components/ChatPanel';
export type { UseChatContextResult } from './ui/hooks/useChatContext';
export { useChatContext } from './ui/hooks/useChatContext';
export type { UseChatThreadOptions, UseChatThreadResult } from './ui/hooks/useChatThread';
export { useChatThread } from './ui/hooks/useChatThread';
export type {
  ChatContextData,
  ChatMessage,
  ChatProviderInfo,
  ChatRequestMetadata,
  ChatSharedProp,
  ChatSuggestedPrompt,
  PendingApprovalItem,
  ThreadSummary,
  ToolCallActivity,
} from './ui/utils/types';
