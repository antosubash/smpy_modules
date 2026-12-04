/** Run one console write, then reload the page props; word a refusal for the viewer. */

import { router } from '@inertiajs/react';
import type { ApiResult } from '@simple-module-py/ui/lib/api';
import { useCallback, useRef, useState } from 'react';

import { useT } from '../utils/i18n';
import { actionErrorKey } from '../utils/labels';

export interface Notice {
  tone: 'error' | 'info';
  text: string;
}

export interface RunAction {
  busy: boolean;
  notice: Notice | null;
  /** `onSuccess` may turn a 200 into a notice (resume's `not_found`); return null for none. */
  perform: <T>(
    call: () => Promise<ApiResult<T>>,
    onSuccess?: (data: T) => Notice | null,
  ) => Promise<void>;
}

export function useRunAction(): RunAction {
  const { t } = useT();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  // `busy` disables the buttons only after a re-render; this drops a second
  // click that lands before it.
  const inFlight = useRef(false);

  const perform = useCallback(
    async <T>(call: () => Promise<ApiResult<T>>, onSuccess?: (data: T) => Notice | null) => {
      if (inFlight.current) return;
      inFlight.current = true;
      setBusy(true);
      setNotice(null);
      const result = await call();
      inFlight.current = false;
      setBusy(false);
      if (result.ok) {
        setNotice(onSuccess ? onSuccess(result.data) : null);
        router.reload();
        return;
      }
      setNotice({ tone: 'error', text: t(actionErrorKey(result.status)) });
      // A 409 means the run moved on under the viewer: show where it is now.
      if (result.status === 409) router.reload();
    },
    [t],
  );

  return { busy, notice, perform };
}
