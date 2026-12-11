// @vitest-environment happy-dom
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ChatDrawerHost, type InertiaPageLike } from './ChatDrawerHost';
import {
  createDomMount,
  createInertiaRouterMock,
  makeJsonResponse,
  pressDrawerShortcut,
} from './chatDrawerTestHarness';

const routerMock = vi.hoisted(() => ({
  mock: null as ReturnType<typeof createInertiaRouterMock> | null,
}));

vi.mock('@inertiajs/react', () => ({
  router: {
    visit: vi.fn(),
    on: (
      eventName: string,
      handler: Parameters<ReturnType<typeof createInertiaRouterMock>['on']>[1],
    ) => {
      if (!routerMock.mock) routerMock.mock = createInertiaRouterMock();
      return routerMock.mock.on(eventName, handler);
    },
  },
}));

describe('ChatDrawerHost trigger placement', () => {
  const dom = createDomMount();

  const chat = { enabled: true, drawer_enabled: true };
  const trigger = () => dom.host?.querySelector<HTMLElement>('[data-testid="chat-drawer-trigger"]');
  const drawer = () => dom.host?.querySelector('[data-testid="chat-drawer"]');
  const news = { url: '/news/', component: 'News/Index', props: { chat } };

  beforeEach(() => {
    routerMock.mock = createInertiaRouterMock();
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
    dom.cleanup();
    vi.restoreAllMocks();
  });

  it.each([
    ['hideOn', { url: '/map/', component: 'Map/Index', props: { chat } }],
    ['chatTrigger: false', { url: '/x/', props: { chat, chatTrigger: false } }],
  ])('%s hides the trigger and shortcut until navigation restores them', async (_, hidden) => {
    const hideOn = (p: InertiaPageLike) => p.component === 'Map/Index';
    await dom.mount(<ChatDrawerHost initialPage={hidden} hideOn={hideOn} />);
    expect(trigger()).toBeNull();
    await pressDrawerShortcut('ctrlKey');
    expect(drawer()).toBeNull();
    await act(async () => routerMock.mock?.emit('success', news));
    expect(trigger()).not.toBeNull();
    await pressDrawerShortcut('metaKey');
    expect(drawer()).not.toBeNull();
    await act(async () => routerMock.mock?.emit('navigate', hidden));
    expect(trigger()).toBeNull();
    expect(drawer()).toBeNull();
  });

  it.each([
    [undefined, ['fixed', 'right-5', 'bottom-5'], []],
    ['bottom-24 left-5', ['fixed', 'bottom-24', 'left-5'], ['bottom-5']],
  ])('triggerClassName=%s merges over the default placement', async (cls, has, lacks) => {
    await dom.mount(
      <ChatDrawerHost initialPage={{ url: '/news/', props: { chat } }} triggerClassName={cls} />,
    );
    const classes = trigger()?.className.split(' ') ?? [];
    for (const name of has) expect(classes).toContain(name);
    for (const name of lacks) expect(classes).not.toContain(name);
  });
});
