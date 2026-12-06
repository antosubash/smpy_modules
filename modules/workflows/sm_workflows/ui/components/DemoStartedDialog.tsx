import { Link } from '@inertiajs/react';
import { Button } from '@simple-module-py/ui/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@simple-module-py/ui/components/ui/dialog';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { useRef, useState } from 'react';

import { runUrl } from '../utils/api';
import { keys, useT } from '../utils/i18n';

interface DemoStartedDialogProps {
  runId: string;
  approvalPath: string;
  onClose: () => void;
}

/** After "Start demo run": the approval link that answers the run's wait, until dismissed. */
export function DemoStartedDialog({ runId, approvalPath, onClose }: DemoStartedDialogProps) {
  const { t } = useT();
  const copy = keys.workflows.runs;
  const input = useRef<HTMLInputElement>(null);
  const [copied, setCopied] = useState(false);
  const link = `${window.location.origin}${approvalPath}`;

  async function copyLink() {
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
    } catch {
      // No clipboard (insecure origin, denied): leave the text selected for a manual copy.
      input.current?.select();
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t(copy.demo_started_title)}</DialogTitle>
          <DialogDescription>{t(copy.demo_started_body)}</DialogDescription>
        </DialogHeader>
        <div className="flex gap-2">
          <Input
            ref={input}
            readOnly
            value={link}
            aria-label={t(copy.copy_link)}
            className="font-mono text-xs"
            onFocus={(e) => e.currentTarget.select()}
          />
          <Button type="button" variant="outline" onClick={copyLink}>
            {copied ? t(copy.copied) : t(copy.copy_link)}
          </Button>
        </div>
        <DialogFooter>
          <Button asChild variant="outline">
            <Link href={runUrl(runId)}>{t(copy.view_run)}</Link>
          </Button>
          <Button asChild>
            <a href={approvalPath}>{t(copy.open_approval)}</a>
          </Button>
          <Button type="button" variant="ghost" onClick={onClose}>
            {t(copy.close)}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
