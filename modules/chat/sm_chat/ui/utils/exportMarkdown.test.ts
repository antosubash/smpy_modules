import { describe, expect, it } from 'vitest';

import { buildMarkdownFilename, formatConversationMarkdown } from './exportMarkdown';
import type { ChatMessage } from './types';

describe('exportMarkdown', () => {
  it('formats title, messages, and tool calls into Markdown', () => {
    const messages: ChatMessage[] = [
      { id: 'u1', role: 'user', content: 'List recent pages' },
      {
        id: 'a1',
        role: 'assistant',
        content: 'Found [Home](/pagebuilder/1/edit).',
        toolCalls: [
          {
            toolCallId: 'tc1',
            toolName: 'pagebuilder__list_pages',
            argsText: '{}',
            status: 'completed',
          },
        ],
      },
    ];

    const md = formatConversationMarkdown(messages, {
      title: 'Page Audit',
      userLabel: 'You',
      assistantLabel: 'Assistant',
    });

    expect(md).toBe(
      '# Page Audit\n\n' +
        '## You\n\nList recent pages\n\n' +
        '## Assistant\n\n_Tools: `pagebuilder__list_pages`_\n\nFound [Home](/pagebuilder/1/edit).\n',
    );
  });

  it('returns empty string when no non-empty messages exist', () => {
    expect(formatConversationMarkdown([])).toBe('');
    expect(formatConversationMarkdown([{ id: 'a1', role: 'assistant', content: '   ' }])).toBe('');
  });

  it('builds safe kebab-case markdown filenames', () => {
    expect(buildMarkdownFilename('Q4 Traffic & SEO Report!')).toBe('q4-traffic-seo-report.md');
    expect(buildMarkdownFilename('')).toBe('conversation.md');
    expect(buildMarkdownFilename(undefined)).toBe('conversation.md');
  });
});
