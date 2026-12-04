import { keys, useT } from '../utils/i18n';

/** A labelled, scrollable JSON value; `null`/`undefined` read as "None". */
export function JsonBlock({ label, value }: { label: string; value: unknown }) {
  const { t } = useT();
  const empty = value === null || value === undefined;
  return (
    <section className="min-w-0 space-y-1.5">
      <h2 className="text-sm font-semibold">{label}</h2>
      {empty ? (
        <p className="text-sm text-muted-foreground">{t(keys.workflows.run.none)}</p>
      ) : (
        <pre className="max-h-72 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-xs">
          {JSON.stringify(value, null, 2)}
        </pre>
      )}
    </section>
  );
}

/** One line of a JSON value, cut to `max` characters. */
export function jsonPreview(value: unknown, max = 80): string {
  if (value === null || value === undefined) return '';
  const text = JSON.stringify(value) ?? '';
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}
