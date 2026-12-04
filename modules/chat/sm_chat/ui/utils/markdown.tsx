/**
 * Lightweight, XSS-safe Markdown renderer.
 *
 * Never uses `dangerouslySetInnerHTML`, never renders raw HTML, and rejects
 * unsafe link schemes (`javascript:`, `data:`, etc.). Internal `/...` links
 * navigate via Inertia `router.visit` so the floating drawer stays alive.
 */

import { router } from '@inertiajs/react';
import type React from 'react';

type SafeUrl =
  | { kind: 'internal'; href: string }
  | { kind: 'external'; href: string }
  | { kind: 'unsafe' };

export function classifyUrl(raw: string): SafeUrl {
  const trimmed = raw.trim();
  if (!trimmed) return { kind: 'unsafe' };
  if (trimmed.startsWith('/') && !trimmed.startsWith('//')) {
    return { kind: 'internal', href: trimmed };
  }
  if (/^https?:\/\//i.test(trimmed)) {
    return { kind: 'external', href: trimmed };
  }
  return { kind: 'unsafe' };
}

const INLINE_TOKEN = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*|\[[^\]]+\]\([^)]+\))/g;

function renderInline(text: string, keyPrefix: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  let lastIndex = 0;
  let tokenIdx = 0;

  for (const match of text.matchAll(INLINE_TOKEN)) {
    const idx = match.index ?? 0;
    if (idx > lastIndex) {
      nodes.push(text.slice(lastIndex, idx));
    }
    const token = match[0];
    const key = `${keyPrefix}-${tokenIdx++}`;

    if (token.startsWith('`') && token.endsWith('`')) {
      nodes.push(
        <code key={key} className="rounded bg-muted px-1 py-0.5 font-mono text-[0.85em]">
          {token.slice(1, -1)}
        </code>,
      );
    } else if (token.startsWith('**') && token.endsWith('**')) {
      nodes.push(
        <strong key={key} className="font-semibold">
          {token.slice(2, -2)}
        </strong>,
      );
    } else if (token.startsWith('*') && token.endsWith('*')) {
      nodes.push(<em key={key}>{token.slice(1, -1)}</em>);
    } else if (token.startsWith('[')) {
      const sep = token.indexOf('](');
      const label = token.slice(1, sep);
      const url = token.slice(sep + 2, -1);
      const safe = classifyUrl(url);
      if (safe.kind === 'internal') {
        nodes.push(
          <a
            key={key}
            href={safe.href}
            className="font-medium text-primary underline underline-offset-2 hover:opacity-80"
            onClick={(event) => {
              if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
              event.preventDefault();
              router.visit(safe.href);
            }}
          >
            {label}
          </a>,
        );
      } else if (safe.kind === 'external') {
        nodes.push(
          <a
            key={key}
            href={safe.href}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium text-primary underline underline-offset-2 hover:opacity-80"
          >
            {label}
          </a>,
        );
      } else {
        nodes.push(label);
      }
    }
    lastIndex = idx + token.length;
  }

  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }
  return nodes;
}

type ListItem = { id: string; text: string };

type Block =
  | { id: string; kind: 'code'; lang: string; content: string }
  | { id: string; kind: 'heading'; level: number; text: string }
  | { id: string; kind: 'ul'; items: ListItem[] }
  | { id: string; kind: 'ol'; items: ListItem[] }
  | { id: string; kind: 'p'; text: string };

function parseBlocks(source: string): Block[] {
  const lines = source.replace(/\r\n/g, '\n').split('\n');
  const blocks: Block[] = [];
  let i = 0;

  while (i < lines.length) {
    const startLine = i;
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
      continue;
    }

    if (line.trimStart().startsWith('```')) {
      const lang = line.trimStart().slice(3).trim();
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].trimStart().startsWith('```')) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      blocks.push({ id: `code-${startLine}`, kind: 'code', lang, content: codeLines.join('\n') });
      continue;
    }

    const heading = line.match(/^(#{1,4})\s+(.+)$/);
    if (heading) {
      blocks.push({
        id: `h-${startLine}`,
        kind: 'heading',
        level: heading[1].length,
        text: heading[2].trim(),
      });
      i += 1;
      continue;
    }

    if (/^\s*[-*]\s+/.test(line)) {
      const items: ListItem[] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push({ id: `ul-${i}`, text: lines[i].replace(/^\s*[-*]\s+/, '') });
        i += 1;
      }
      blocks.push({ id: `ul-${startLine}`, kind: 'ul', items });
      continue;
    }

    if (/^\s*\d+\.\s+/.test(line)) {
      const items: ListItem[] = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push({ id: `ol-${i}`, text: lines[i].replace(/^\s*\d+\.\s+/, '') });
        i += 1;
      }
      blocks.push({ id: `ol-${startLine}`, kind: 'ol', items });
      continue;
    }

    const paraLines: string[] = [line];
    i += 1;
    while (
      i < lines.length &&
      lines[i].trim() !== '' &&
      !lines[i].trimStart().startsWith('```') &&
      !/^(#{1,4})\s+/.test(lines[i]) &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i])
    ) {
      paraLines.push(lines[i]);
      i += 1;
    }
    blocks.push({ id: `p-${startLine}`, kind: 'p', text: paraLines.join('\n') });
  }
  return blocks;
}

export function SafeMarkdown({ content }: { content: string }) {
  const blocks = parseBlocks(content);
  return (
    <div className="space-y-2 text-sm leading-relaxed break-words">
      {blocks.map((block) => {
        if (block.kind === 'code') {
          return (
            <pre
              key={block.id}
              className="overflow-x-auto rounded-md border bg-muted/70 p-3 font-mono text-xs"
            >
              <code>{block.content}</code>
            </pre>
          );
        }
        if (block.kind === 'heading') {
          const cls =
            block.level <= 2 ? 'text-base font-semibold mt-2' : 'text-sm font-semibold mt-1.5';
          return (
            <p key={block.id} className={cls}>
              {renderInline(block.text, block.id)}
            </p>
          );
        }
        if (block.kind === 'ul') {
          return (
            <ul key={block.id} className="list-disc space-y-1 pl-5">
              {block.items.map((item) => (
                <li key={item.id}>{renderInline(item.text, item.id)}</li>
              ))}
            </ul>
          );
        }
        if (block.kind === 'ol') {
          return (
            <ol key={block.id} className="list-decimal space-y-1 pl-5">
              {block.items.map((item) => (
                <li key={item.id}>{renderInline(item.text, item.id)}</li>
              ))}
            </ol>
          );
        }
        return (
          <p key={block.id} className="whitespace-pre-wrap">
            {renderInline(block.text, block.id)}
          </p>
        );
      })}
    </div>
  );
}
