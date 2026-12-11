// First: registers every module's Puck blocks before the first render.
import './blocks';
import { createInertiaApp, router } from '@inertiajs/react';
import { ChatDrawerHost } from '@simple-module-py/chat';
import {
  bootI18nFromInitialPage,
  type I18nPageBlock,
  subscribeI18nToNavigation,
} from '@simple-module-py/i18n/inertia';
import { initTheme } from '@simple-module-py/ui/lib/theme';
import { createRoot } from 'react-dom/client';
import { startAnalytics } from './analytics';
import { resolvePage } from './pages';

createInertiaApp({
  resolve: async (name) => {
    return await resolvePage(name);
  },
  setup({ el, App, props }) {
    const initial = (props.initialPage.props as { i18n?: I18nPageBlock }).i18n;
    bootI18nFromInitialPage(initial);
    const stopI18n = subscribeI18nToNavigation(router);
    const stopAnalytics = startAnalytics(props.initialPage);
    const stopTheme = initTheme();
    if (import.meta.hot) {
      import.meta.hot.dispose(stopI18n);
      import.meta.hot.dispose(stopAnalytics);
      import.meta.hot.dispose(stopTheme);
    }
    createRoot(el).render(
      <>
        <App {...props} />
        <ChatDrawerHost initialPage={props.initialPage} />
      </>,
    );
  },
  progress: {
    color: '#4B5563',
    delay: 150,
  },
});
