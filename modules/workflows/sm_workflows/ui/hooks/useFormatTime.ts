/** `formatTime` bound to the console's language. */

import { useCallback } from 'react';

import { useT } from '../utils/i18n';
import { formatTime } from '../utils/labels';

export function useFormatTime(): (value: string | null | undefined) => string {
  const { locale } = useT();
  return useCallback((value) => formatTime(value, locale), [locale]);
}
