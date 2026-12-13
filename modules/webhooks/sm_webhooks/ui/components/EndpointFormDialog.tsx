/** Create/Edit modal dialog for a webhook endpoint. */

import { Button } from '@simple-module-py/ui/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@simple-module-py/ui/components/ui/dialog';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { type FormEvent, useEffect, useState } from 'react';

import { keys, useT } from '../utils/i18n';
import type { EndpointCreatePayload, EndpointItem, EventTypeItem } from '../utils/types';

interface EndpointFormDialogProps {
  open: boolean;
  editing: EndpointItem | null;
  events: EventTypeItem[];
  submitting: boolean;
  error: string | null;
  onClose: () => void;
  onSubmit: (payload: EndpointCreatePayload) => void;
}

export function EndpointFormDialog({
  open,
  editing,
  events,
  submitting,
  error,
  onClose,
  onSubmit,
}: EndpointFormDialogProps) {
  const { t } = useT();
  const copy = keys.webhooks.form;

  const [name, setName] = useState('');
  const [url, setUrl] = useState('');
  const [selected, setSelected] = useState<string[]>([]);
  const [enabled, setEnabled] = useState(true);
  const [localError, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setName(editing?.name ?? '');
    setUrl(editing?.url ?? '');
    setSelected(editing ? [...editing.events] : events.length > 0 ? [events[0].name] : []);
    setEnabled(editing ? editing.enabled : true);
    setLocalError(null);
  }, [open, editing, events]);

  function toggleEvent(eventName: string) {
    setSelected((prev) =>
      prev.includes(eventName) ? prev.filter((item) => item !== eventName) : [...prev, eventName],
    );
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const trimmedName = name.trim();
    const trimmedUrl = url.trim();
    if (!trimmedName || !trimmedUrl || selected.length === 0) {
      setLocalError(t(copy.validation_required));
      return;
    }
    setLocalError(null);
    onSubmit({ name: trimmedName, url: trimmedUrl, events: selected, enabled });
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen && !submitting) onClose();
      }}
    >
      <DialogContent data-testid="endpoint-form-dialog" className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{editing ? t(copy.edit_title) : t(copy.create_title)}</DialogTitle>
        </DialogHeader>
        <form className="space-y-4" onSubmit={handleSubmit}>
          <div className="space-y-1">
            <label htmlFor="webhook-name" className="text-sm font-medium">
              {t(copy.name_label)}
            </label>
            <Input
              id="webhook-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={t(copy.name_placeholder)}
            />
          </div>

          <div className="space-y-1">
            <label htmlFor="webhook-url" className="text-sm font-medium">
              {t(copy.url_label)}
            </label>
            <Input
              id="webhook-url"
              type="url"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder={t(copy.url_placeholder)}
            />
          </div>

          <div className="space-y-2">
            <p className="text-sm font-medium">{t(copy.events_label)}</p>
            {events.length === 0 ? (
              <p className="text-xs text-muted-foreground">{t(copy.events_empty)}</p>
            ) : (
              <div className="max-h-40 space-y-1.5 overflow-y-auto rounded-md border p-2.5">
                {events.map((ev) => (
                  <label key={ev.name} className="flex items-start gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={selected.includes(ev.name)}
                      onChange={() => toggleEvent(ev.name)}
                      className="mt-1"
                    />
                    <span>
                      <span className="font-mono text-xs">{ev.name}</span>
                      <span className="ml-2 text-xs text-muted-foreground">{t(ev.label_key)}</span>
                    </span>
                  </label>
                ))}
              </div>
            )}
          </div>

          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={enabled}
              onChange={(e) => setEnabled(e.target.checked)}
            />
            <span>{t(copy.enabled_label)}</span>
          </label>

          {(localError || error) && (
            <p role="alert" className="text-sm text-destructive">
              {localError ?? error}
            </p>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="outline" onClick={onClose} disabled={submitting}>
              {t(copy.cancel)}
            </Button>
            <Button type="submit" disabled={submitting}>
              {submitting ? t(copy.saving) : t(copy.save)}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
