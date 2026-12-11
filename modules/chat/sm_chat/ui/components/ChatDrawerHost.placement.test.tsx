// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ChatDrawerHost, type InertiaPageLike } from './ChatDrawerHost';

type SuccessHandler = (event: { detail: { page: InertiaPageLike } }) => void;
const listeners = new Map<string, Set<SuccessHandler>>();

vi.mock('@inertiajs/react', () => ({
  router: {
    visit: vi.fn(),
    on: (eventName: string, handler: SuccessHandler) => {
      let bucket = listeners.get(eventName);
      if (!bucket) {
        bucket = new Set();
        listeners.set(eventName, bucket);
      }
      bucket.add(handler);
      return () => bucket?.delete(handler);
    },
  },
}));

(globalThis as unknown as { React: unknown }).React = React;
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function emitEvent(eventName: 'success' | 'navigate', page: InertiaPageLike) {
  for (const fn of listeners.get(eventName) ?? []) fn({ detail: { page } });
}

const pressShortcut = (mod: 'ctrlKey' | 'metaKey') =>
  act(async () => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'K', shiftKey: true, [mod]: true }));
  });

const makeJsonResponse = (data: unknown, status = 200): Response =>
  new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });

describe('ChatDrawerHost trigger placement', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  const chat = { enabled: true, drawer_enabled: true };
  const trigger = () => host?.querySelector<HTMLElement>('[data-testid="chat-drawer-trigger"]');
  const drawer = () => host?.querySelector('[data-testid="chat-drawer"]');
  const news = { url: '/news/', component: 'News/Index', props: { chat } };

  beforeEach(() => {
    listeners.clear();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/api/chat/context') {
        return makeJsonResponse({
          agent_id: 'chat.assistant',
          drawer_enabled: true,
          ai_configured: true,
          providers: [],
          suggested_prompts: [],
        });
      }
      if (url.startsWith('/api/ai/threads?')) return makeJsonResponse({ threads: [] });
      return makeJsonResponse({}, 404);
    });
  });

  afterEach(() => {
    act(() => root?.unmount());
    host?.remove();
    vi.restoreAllMocks();
  });

  async function mount(node: React.ReactElement) {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(node);
    });
  }

  it.each([
    ['hideOn', { url: '/map/', component: 'Map/Index', props: { chat } }],
    ['chatTrigger: false', { url: '/x/', props: { chat, chatTrigger: false } }],
  ])('%s hides the trigger and shortcut until navigation restores them', async (_, hidden) => {
    const hideOn = (p: InertiaPageLike) => p.component === 'Map/Index';
    await mount(<ChatDrawerHost initialPage={hidden} hideOn={hideOn} />);
    expect(trigger()).toBeNull();
    await pressShortcut('ctrlKey');
    expect(drawer()).toBeNull();
    await act(async () => emitEvent('success', news));
    expect(trigger()).not.toBeNull();
    await pressShortcut('metaKey');
    expect(drawer()).not.toBeNull();
    await act(async () => emitEvent('navigate', hidden));
    expect(trigger()).toBeNull();
    expect(drawer()).toBeNull();
  });

  it.each([
    [undefined, ['fixed', 'right-5', 'bottom-5'], []],
    ['bottom-24 left-5', ['fixed', 'bottom-24', 'left-5'], ['bottom-5']],
  ])('triggerClassName=%s merges over the default placement', async (cls, has, lacks) => {
    await mount(
      <ChatDrawerHost initialPage={{ url: '/news/', props: { chat } }} triggerClassName={cls} />,
    );
    const classes = trigger()?.className.split(' ') ?? [];
    for (const name of has) expect(classes).toContain(name);
    for (const name of lacks) expect(classes).not.toContain(name);
  });
});
