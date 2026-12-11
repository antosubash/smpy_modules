import { cn } from '@simple-module-py/ui/lib/utils';

import type { Notice } from '../hooks/useRunAction';

/** The inline result of an action: an alert when it failed, a status line otherwise. */
export function NoticeBanner({ notice, compact = false }: { notice: Notice; compact?: boolean }) {
  return (
    <p
      role={notice.tone === 'error' ? 'alert' : 'status'}
      className={cn(
        'rounded-md border',
        compact ? 'px-2.5 py-1.5 text-xs' : 'p-3 text-sm',
        notice.tone === 'error'
          ? 'border-destructive/40 bg-destructive/10 text-destructive'
          : 'border-primary/30 bg-primary/5',
      )}
    >
      {notice.text}
    </p>
  );
}
