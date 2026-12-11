/** Warn before leaving the preferences page with unsaved edits. */

import { router } from '@inertiajs/react';
import { useEffect, useRef } from 'react';

import { keys, useT } from '../utils/i18n';

export function useUnsavedGuard(dirty: boolean): void {
  const { t } = useT();
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;
  const tRef = useRef(t);
  tRef.current = t;

  useEffect(() => {
    const offBefore = router.on('before', (event) => {
      if (!dirtyRef.current || event.detail.visit.only.length > 0) return;
      if (!window.confirm(tRef.current(keys.notifications.preferences.unsaved_changes))) {
        event.preventDefault();
      }
    });
    const onUnload = (event: BeforeUnloadEvent) => {
      if (!dirtyRef.current) return;
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', onUnload);
    return () => {
      offBefore();
      window.removeEventListener('beforeunload', onUnload);
    };
  }, []);
}
