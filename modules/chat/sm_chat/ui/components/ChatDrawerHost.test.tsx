// @vitest-environment happy-dom
import * as React from 'react';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ChatDrawerHost, type InertiaPageLike } from './ChatDrawerHost';

type SuccessHandler = (event: { detail: { page: InertiaPageLike } }) => void;
const listeners = new Map<string, Set<SuccessHandler>>();
const visitMock = vi.fn();

vi.mock('@inertiajs/react', () => ({
  router: {
    visit: (...args: unknown[]) => visitMock(...args),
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

function emitSuccess(page: InertiaPageLike) {
  emitEvent('success', page);
}

function makeJsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('ChatDrawerHost', () => {
  let root: Root | undefined;
  let host: HTMLDivElement | undefined;

  beforeEach(() => {
    listeners.clear();
    visitMock.mockReset();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/api/chat/context') {
        return makeJsonResponse({
          agent_id: 'chat.assistant',
          drawer_enabled: true,
          ai_configured: true,
          providers: [{ id: 'news', title: 'News' }],
          suggested_prompts: [
            {
              id: 's1',
              provider_id: 'news',
              provider_title: 'News',
              label: 'Latest news',
              prompt: 'Show latest news',
            },
          ],
        });
      }
      if (url.startsWith('/api/ai/threads?')) {
        return makeJsonResponse({ threads: [] });
      }
      if (url === '/api/ai/threads') {
        return makeJsonResponse(
          {
            id: 'thread-1',
            agent_id: 'chat.assistant',
            scope_type: null,
            scope_id: null,
            title: 'Show latest news',
            status: 'idle',
            usage: { input_tokens: 0, output_tokens: 0, requests: 0 },
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
          201,
        );
      }
      if (url === '/api/ai/threads/thread-1/messages') {
        return new Response(
          'data: {"type":"TEXT_MESSAGE_CONTENT","messageId":"m1","delta":"Done"}\n\ndata: {"type":"RUN_FINISHED"}\n\n',
          { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
        );
      }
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

  it('is hidden when chat prop is absent or on /chat/', async () => {
    await mount(<ChatDrawerHost initialPage={{ url: '/ai/', props: {} }} />);
    expect(host?.querySelector('[data-testid="chat-drawer-trigger"]')).toBeNull();

    await act(async () => {
      emitSuccess({
        url: '/chat/',
        component: 'Chat/Index',
        props: { chat: { enabled: true, drawer_enabled: true } },
      });
    });
    expect(host?.querySelector('[data-testid="chat-drawer-trigger"]')).toBeNull();

    // Browser back/forward restoration emits Inertia `navigate`
    await act(async () => {
      emitEvent('navigate', {
        url: '/analytics/',
        component: 'Analytics/Index',
        props: { chat: { enabled: true, drawer_enabled: true } },
      });
    });
    expect(host?.querySelector('[data-testid="chat-drawer-trigger"]')).not.toBeNull();
  });

  it('resets drawer state when user account changes', async () => {
    await mount(
      <ChatDrawerHost
        initialPage={{
          url: '/news/',
          props: {
            auth: { user: { id: 'user-a' } },
            chat: { enabled: true, drawer_enabled: true },
          },
        }}
      />,
    );
    await act(async () => {
      host?.querySelector<HTMLButtonElement>('[data-testid="chat-drawer-trigger"]')?.click();
    });
    expect(host?.querySelector('[data-testid="chat-drawer"]')).not.toBeNull();

    // Switching account unmounts & remounts the session cleanly (drawer closed, fresh state)
    await act(async () => {
      emitSuccess({
        url: '/news/',
        props: {
          auth: { user: { id: 'user-b' } },
          chat: { enabled: true, drawer_enabled: true },
        },
      });
    });
    expect(host?.querySelector('[data-testid="chat-drawer"]')).toBeNull();
    expect(host?.querySelector('[data-testid="chat-drawer-trigger"]')).not.toBeNull();

    // Re-open as user-b in tenant-a, then switch active tenant to tenant-b
    await act(async () => {
      emitSuccess({
        url: '/news/',
        props: {
          auth: { user: { id: 'user-b' } },
          tenant: { active: { id: 'tenant-a' } },
          chat: { enabled: true, drawer_enabled: true },
        },
      });
    });
    await act(async () => {
      host?.querySelector<HTMLButtonElement>('[data-testid="chat-drawer-trigger"]')?.click();
    });
    expect(host?.querySelector('[data-testid="chat-drawer"]')).not.toBeNull();

    await act(async () => {
      emitSuccess({
        url: '/news/',
        props: {
          auth: { user: { id: 'user-b' } },
          tenant: { active: { id: 'tenant-b' } },
          chat: { enabled: true, drawer_enabled: true },
        },
      });
    });
    expect(host?.querySelector('[data-testid="chat-drawer"]')).toBeNull();
  });

  it('opens on click and Ctrl+Shift+K, persists across navigation, and sends current_path', async () => {
    await mount(
      <ChatDrawerHost
        initialPage={{
          url: '/news/',
          component: 'News/Index',
          props: {
            chat: { enabled: true, drawer_enabled: true },
            i18n: { locale: 'en' },
            csrfToken: 'tok-1',
          },
        }}
      />,
    );

    const trigger = host?.querySelector<HTMLButtonElement>('[data-testid="chat-drawer-trigger"]');
    expect(trigger).not.toBeNull();

    // Open with Ctrl+Shift+K
    await act(async () => {
      window.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'K', ctrlKey: true, shiftKey: true }),
      );
    });
    expect(host?.querySelector('[data-testid="chat-drawer"]')).not.toBeNull();

    // Navigate to another admin page — drawer stays open and updates path
    await act(async () => {
      emitSuccess({
        url: '/analytics/',
        component: 'Analytics/Index',
        props: {
          chat: { enabled: true, drawer_enabled: true },
          i18n: { locale: 'de' },
          csrfToken: 'tok-2',
        },
      });
    });
    expect(host?.querySelector('[data-testid="chat-drawer"]')).not.toBeNull();

    // Click suggested prompt and verify request_metadata has updated current_path
    const promptBtn = Array.from(host?.querySelectorAll('button') ?? []).find((b) =>
      b.textContent?.includes('Latest news'),
    );
    expect(promptBtn).toBeDefined();
    await act(async () => {
      promptBtn?.click();
    });

    const msgCall = (globalThis.fetch as unknown as ReturnType<typeof vi.fn>).mock.calls.find(
      ([url]) => String(url) === '/api/ai/threads/thread-1/messages',
    );
    expect(msgCall).toBeDefined();
    expect(JSON.parse(String(msgCall?.[1]?.body))).toEqual({
      content: 'Show latest news',
      request_metadata: {
        current_path: '/analytics/',
        current_component: 'Analytics/Index',
        locale: 'de',
      },
    });
  });

  describe('trigger placement', () => {
    const chat = { enabled: true, drawer_enabled: true };
    const trigger = () => host?.querySelector<HTMLElement>('[data-testid="chat-drawer-trigger"]');

    it('renders the default placement when no props are given', async () => {
      await mount(<ChatDrawerHost initialPage={{ url: '/news/', props: { chat } }} />);
      expect(trigger()?.className).toContain('fixed');
      expect(trigger()?.className).toContain('right-5');
      expect(trigger()?.className).toContain('bottom-5');
    });

    it('hideOn hides the trigger and reacts to navigation', async () => {
      const hideOn = (p: InertiaPageLike) => p.component === 'Map/Index';
      await mount(
        <ChatDrawerHost
          initialPage={{ url: '/map/', component: 'Map/Index', props: { chat } }}
          hideOn={hideOn}
        />,
      );
      expect(trigger()).toBeNull();

      await act(async () => {
        emitSuccess({ url: '/news/', component: 'News/Index', props: { chat } });
      });
      expect(trigger()).not.toBeNull();

      await act(async () => {
        emitEvent('navigate', { url: '/map/', component: 'Map/Index', props: { chat } });
      });
      expect(trigger()).toBeNull();
    });

    it('hides when the page sets chatTrigger: false', async () => {
      await mount(<ChatDrawerHost initialPage={{ url: '/news/', props: { chat } }} />);
      expect(trigger()).not.toBeNull();
      await act(async () => {
        emitSuccess({ url: '/x/', props: { chat, chatTrigger: false } });
      });
      expect(trigger()).toBeNull();
      await act(async () => {
        emitSuccess({ url: '/y/', props: { chat } });
      });
      expect(trigger()).not.toBeNull();
    });

    it('triggerClassName overrides the default position', async () => {
      await mount(
        <ChatDrawerHost
          initialPage={{ url: '/news/', props: { chat } }}
          triggerClassName="bottom-24 left-5"
        />,
      );
      const cls = trigger()?.className ?? '';
      expect(cls).toContain('bottom-24');
      expect(cls).not.toContain('bottom-5');
      expect(cls).toContain('left-5');
    });
  });
});
