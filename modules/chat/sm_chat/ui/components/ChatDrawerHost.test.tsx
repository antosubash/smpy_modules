// @vitest-environment happy-dom
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ChatDrawerHost } from './ChatDrawerHost';
import {
  createDomMount,
  createInertiaRouterMock,
  makeJsonResponse,
  pressDrawerShortcut,
} from './chatDrawerTestHarness';

const routerMock = vi.hoisted(() => ({
  visit: vi.fn(),
  mock: null as ReturnType<typeof createInertiaRouterMock> | null,
}));

vi.mock('@inertiajs/react', () => ({
  router: {
    visit: (...args: unknown[]) => routerMock.visit(...args),
    on: (
      eventName: string,
      handler: Parameters<ReturnType<typeof createInertiaRouterMock>['on']>[1],
    ) => {
      if (!routerMock.mock) routerMock.mock = createInertiaRouterMock();
      return routerMock.mock.on(eventName, handler);
    },
  },
}));

describe('ChatDrawerHost', () => {
  const dom = createDomMount();

  beforeEach(() => {
    routerMock.mock = createInertiaRouterMock();
    routerMock.visit.mockReset();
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
      if (url.startsWith('/api/ai/threads?')) return makeJsonResponse({ threads: [] });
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
    dom.cleanup();
    vi.restoreAllMocks();
  });

  it('is hidden when chat prop is absent or on /chat/', async () => {
    await dom.mount(<ChatDrawerHost initialPage={{ url: '/admin/ai/', props: {} }} />);
    expect(dom.host?.querySelector('[data-testid="chat-drawer-trigger"]')).toBeNull();

    await act(async () => {
      routerMock.mock?.emit('success', {
        url: '/chat/',
        component: 'Chat/Index',
        props: { chat: { enabled: true, drawer_enabled: true } },
      });
    });
    expect(dom.host?.querySelector('[data-testid="chat-drawer-trigger"]')).toBeNull();

    // Browser back/forward restoration emits Inertia `navigate`
    await act(async () => {
      routerMock.mock?.emit('navigate', {
        url: '/analytics/',
        component: 'Analytics/Index',
        props: { chat: { enabled: true, drawer_enabled: true } },
      });
    });
    expect(dom.host?.querySelector('[data-testid="chat-drawer-trigger"]')).not.toBeNull();
  });

  it('resets drawer state when user account changes', async () => {
    await dom.mount(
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
      dom.host?.querySelector<HTMLButtonElement>('[data-testid="chat-drawer-trigger"]')?.click();
    });
    expect(dom.host?.querySelector('[data-testid="chat-drawer"]')).not.toBeNull();

    // Switching account unmounts & remounts the session cleanly (drawer closed, fresh state)
    await act(async () => {
      routerMock.mock?.emit('success', {
        url: '/news/',
        props: {
          auth: { user: { id: 'user-b' } },
          chat: { enabled: true, drawer_enabled: true },
        },
      });
    });
    expect(dom.host?.querySelector('[data-testid="chat-drawer"]')).toBeNull();
    expect(dom.host?.querySelector('[data-testid="chat-drawer-trigger"]')).not.toBeNull();

    // Re-open as user-b in tenant-a, then switch active tenant to tenant-b
    await act(async () => {
      routerMock.mock?.emit('success', {
        url: '/news/',
        props: {
          auth: { user: { id: 'user-b' } },
          tenant: { active: { id: 'tenant-a' } },
          chat: { enabled: true, drawer_enabled: true },
        },
      });
    });
    await act(async () => {
      dom.host?.querySelector<HTMLButtonElement>('[data-testid="chat-drawer-trigger"]')?.click();
    });
    expect(dom.host?.querySelector('[data-testid="chat-drawer"]')).not.toBeNull();

    await act(async () => {
      routerMock.mock?.emit('success', {
        url: '/news/',
        props: {
          auth: { user: { id: 'user-b' } },
          tenant: { active: { id: 'tenant-b' } },
          chat: { enabled: true, drawer_enabled: true },
        },
      });
    });
    expect(dom.host?.querySelector('[data-testid="chat-drawer"]')).toBeNull();
  });

  it('opens on click and Ctrl+Shift+K, persists across navigation, and sends current_path', async () => {
    await dom.mount(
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
        emptyTitle="Custom Drawer Title"
        emptyDescription="Custom drawer helper text."
      />,
    );

    const trigger = dom.host?.querySelector<HTMLButtonElement>(
      '[data-testid="chat-drawer-trigger"]',
    );
    expect(trigger).not.toBeNull();

    // Open with Ctrl+Shift+K
    await pressDrawerShortcut('ctrlKey');
    const drawer = dom.host?.querySelector('[data-testid="chat-drawer"]');
    expect(drawer).not.toBeNull();
    expect(drawer?.textContent).toContain('Custom Drawer Title');
    expect(drawer?.textContent).toContain('Custom drawer helper text.');

    // Navigate to another admin page — drawer stays open and updates path
    await act(async () => {
      routerMock.mock?.emit('success', {
        url: '/analytics/',
        component: 'Analytics/Index',
        props: {
          chat: { enabled: true, drawer_enabled: true },
          i18n: { locale: 'de' },
          csrfToken: 'tok-2',
        },
      });
    });
    expect(dom.host?.querySelector('[data-testid="chat-drawer"]')).not.toBeNull();

    // Click suggested prompt and verify request_metadata has updated current_path
    const promptBtn = Array.from(dom.host?.querySelectorAll('button') ?? []).find((b) =>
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
});
