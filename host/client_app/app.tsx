// First: registers every module's Puck blocks before the first render.
import './blocks';
import { createInertiaApp, router } from '@inertiajs/react';
import { ChatDrawerHost } from '@simple-module-py/chat';
import { configureI18n, updateI18n } from '@simple-module-py/i18n';
import { initTheme } from '@simple-module-py/ui/lib/theme';
import { createRoot } from 'react-dom/client';
import { startAnalytics } from './analytics';
import { resolvePage } from './pages';

type I18nBlock = {
  locale: string;
  supportedLocales?: string[];
  messages: Record<string, string> | null;
};

createInertiaApp({
  resolve: async (name) => {
    return await resolvePage(name);
  },
  setup({ el, App, props }) {
    const initial = (props.initialPage.props as { i18n?: I18nBlock }).i18n;
    configureI18n({
      locale: initial?.locale ?? 'en',
      messages: initial?.messages ?? {},
    });
    router.on('success', (event) => {
      const block = (event.detail.page.props as { i18n?: I18nBlock }).i18n;
      // A non-null catalog is the server's signal that the client needs it; it
      // sends `null` while the cached one is still good. Gating on a locale
      // change dropped the catalog that arrives when only the *audience*
      // changes: signing in swaps the public snapshot for one with admin-only
      // modules at the same locale, and admin screens showed raw keys.
      if (block?.messages) {
        updateI18n({ locale: block.locale, messages: block.messages });
      }
    });
    const stopAnalytics = startAnalytics(props.initialPage);
    const stopTheme = initTheme();
    if (import.meta.hot) {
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
