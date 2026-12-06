/** Run one console write, then reload the page props; word a refusal for the viewer. */

import { router } from '@inertiajs/react';
import type { ApiResult } from '@simple-module-py/ui/lib/api';
import { useCallback, useRef, useState } from 'react';
import { toast } from 'sonner';

import { useT } from '../utils/i18n';
import { actionErrorKey, MAX_NOTE_LENGTH } from '../utils/labels';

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
    /** Translation key of a success toast, shown when the call succeeds. */
    successText?: string,
    /** Words a refusal by its status (default: {@link actionErrorKey}). */
    errorKey?: (status: number) => string,
  ) => Promise<void>;
  /** Drop the notice; with `tone`, only a notice of that tone (an error stays unless asked). */
  clearNotice: (tone?: Notice['tone']) => void;
}

export function useRunAction(): RunAction {
  const { t } = useT();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  // `busy` disables the buttons only after a re-render; this drops a second
  // click that lands before it.
  const inFlight = useRef(false);

  const perform = useCallback(
    async <T>(
      call: () => Promise<ApiResult<T>>,
      onSuccess?: (data: T) => Notice | null,
      successText?: string,
      errorKey: (status: number) => string = actionErrorKey,
    ) => {
      if (inFlight.current) return;
      inFlight.current = true;
      setBusy(true);
      setNotice(null);
      const result = await call();
      inFlight.current = false;
      setBusy(false);
      if (result.ok) {
        setNotice(onSuccess ? onSuccess(result.data) : null);
        if (successText) toast.success(t(successText));
        router.reload();
        return;
      }
      setNotice({ tone: 'error', text: t(errorKey(result.status), { max: MAX_NOTE_LENGTH }) });
      // A 409 means the run moved on under the viewer: show where it is now.
      if (result.status === 409) router.reload();
    },
    [t],
  );

  const clearNotice = useCallback(
    (tone?: Notice['tone']) => setNotice((n) => (tone && n?.tone !== tone ? n : null)),
    [],
  );

  return { busy, notice, perform, clearNotice };
}
