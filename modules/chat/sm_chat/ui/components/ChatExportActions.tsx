/** Header actions to copy or download the current chat conversation as Markdown. */

import { Button } from '@simple-module-py/ui/components/ui/button';
import { Check, Copy, Download } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';

import {
  buildMarkdownFilename,
  downloadMarkdown,
  formatConversationMarkdown,
} from '../utils/exportMarkdown';
import { keys, useT } from '../utils/i18n';
import type { ChatMessage } from '../utils/types';

export type ChatExportActionsProps = {
  messages: ChatMessage[];
  threadTitle?: string;
};

export function ChatExportActions({ messages, threadTitle }: ChatExportActionsProps) {
  const { t } = useT();
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) clearTimeout(timerRef.current);
    };
  }, []);

  if (messages.length === 0) return null;

  const buildMarkdown = () =>
    formatConversationMarkdown(messages, {
      title: threadTitle,
      userLabel: t(keys.chat.messages.you),
      assistantLabel: t(keys.chat.messages.assistant),
    });

  const handleCopy = async () => {
    const md = buildMarkdown();
    if (!md || !navigator.clipboard) return;
    try {
      await navigator.clipboard.writeText(md);
      setCopied(true);
      if (timerRef.current !== null) clearTimeout(timerRef.current);
      timerRef.current = setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard write unavailable or denied
    }
  };

  const handleDownload = () => {
    const md = buildMarkdown();
    if (!md) return;
    downloadMarkdown(md, buildMarkdownFilename(threadTitle));
  };

  return (
    <div className="flex items-center justify-end gap-1.5 border-b px-4 py-1.5">
      <Button
        type="button"
        variant="ghost"
        size="xs"
        onClick={() => void handleCopy()}
        data-testid="chat-copy-markdown"
      >
        {copied ? (
          <Check className="mr-1 size-3.5" aria-hidden="true" />
        ) : (
          <Copy className="mr-1 size-3.5" aria-hidden="true" />
        )}
        {copied ? t(keys.chat.messages.copied_markdown) : t(keys.chat.messages.copy_markdown)}
      </Button>
      <Button
        type="button"
        variant="ghost"
        size="xs"
        onClick={handleDownload}
        data-testid="chat-download-markdown"
      >
        <Download className="mr-1 size-3.5" aria-hidden="true" />
        {t(keys.chat.messages.download_markdown)}
      </Button>
    </div>
  );
}
