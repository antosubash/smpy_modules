/** Format and download a chat conversation as Markdown. */

import type { ChatMessage } from './types';

export type ExportMarkdownOptions = {
  title?: string;
  userLabel?: string;
  assistantLabel?: string;
};

/** Format chat messages into a clean Markdown document. */
export function formatConversationMarkdown(
  messages: ChatMessage[],
  options: ExportMarkdownOptions = {},
): string {
  const userLabel = options.userLabel ?? 'You';
  const assistantLabel = options.assistantLabel ?? 'Assistant';
  const sections: string[] = [];

  const cleanTitle = options.title?.trim();
  if (cleanTitle) {
    sections.push(`# ${cleanTitle}`);
  }

  for (const msg of messages) {
    const body = msg.content.trim();
    const tools = msg.toolCalls ?? [];
    if (!body && tools.length === 0) continue;

    const heading = msg.role === 'user' ? userLabel : assistantLabel;
    const parts: string[] = [`## ${heading}`];
    if (tools.length > 0) {
      const toolNames = tools.map((tc) => `\`${tc.toolName}\``).join(', ');
      parts.push(`_Tools: ${toolNames}_`);
    }
    if (body) {
      parts.push(body);
    }
    sections.push(parts.join('\n\n'));
  }

  return sections.length > 0 ? `${sections.join('\n\n')}\n` : '';
}

/** Build a safe `.md` filename from an optional conversation title. */
export function buildMarkdownFilename(title?: string): string {
  const slug = (title ?? '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64);
  return `${slug || 'conversation'}.md`;
}

/** Trigger a browser download for a Markdown string. */
export function downloadMarkdown(markdown: string, filename: string): void {
  const blob = new Blob([markdown], { type: 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}
