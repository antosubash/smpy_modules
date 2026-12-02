// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { type AiStatusProps, useAiStatus } from '../hooks/useAiStatus';
import { AiAssistButton } from './AiAssistButton';

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let pageProps: { ai?: Partial<AiStatusProps> } = {};

vi.mock('@inertiajs/react', () => ({
  usePage: () => ({ props: pageProps }),
}));

function StatusProbe({ onCapture }: { onCapture: (status: AiStatusProps) => void }) {
  onCapture(useAiStatus());
  return null;
}

describe('useAiStatus and AiAssistButton', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
    pageProps = {};
  });

  async function mount(node: React.ReactElement) {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(node);
    });
  }

  it('returns all-false defaults when the ai shared prop is absent', async () => {
    let captured: AiStatusProps | undefined;
    await mount(
      <StatusProbe
        onCapture={(value) => {
          captured = value;
        }}
      />,
    );
    expect(captured).toEqual({ chat: false, fast: false, vision: false, embedding: false });
  });

  it('hides the button by default when the requested tier is unavailable', async () => {
    pageProps = { ai: { chat: false, fast: false, vision: false, embedding: false } };
    await mount(<AiAssistButton />);
    expect(host?.querySelector('button')).toBeNull();
  });

  it('renders and fires onClick when the requested tier is available', async () => {
    pageProps = { ai: { chat: true, fast: true, vision: false, embedding: false } };
    const onClick = vi.fn();
    await mount(<AiAssistButton tier="fast" label="Draft summary" onClick={onClick} />);
    const button = host?.querySelector('button');
    expect(button).not.toBeNull();
    expect(button?.disabled).toBe(false);
    expect(button?.textContent).toContain('Draft summary');

    await act(async () => {
      button?.click();
    });
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('disables with an explanatory title when whenUnavailable is disable', async () => {
    pageProps = { ai: { chat: true, fast: true, vision: false, embedding: false } };
    await mount(<AiAssistButton tier="vision" whenUnavailable="disable" />);
    const button = host?.querySelector('button');
    expect(button).not.toBeNull();
    expect(button?.disabled).toBe(true);
    expect(button?.title).toBe('AI is not configured for this action');
  });

  it('disables and sets aria-busy while loading', async () => {
    pageProps = { ai: { chat: true, fast: true, vision: true, embedding: false } };
    const onClick = vi.fn();
    await mount(<AiAssistButton loading onClick={onClick} />);
    const button = host?.querySelector('button');
    expect(button?.disabled).toBe(true);
    expect(button?.getAttribute('aria-busy')).toBe('true');

    await act(async () => {
      button?.click();
    });
    expect(onClick).not.toHaveBeenCalled();
  });
});
