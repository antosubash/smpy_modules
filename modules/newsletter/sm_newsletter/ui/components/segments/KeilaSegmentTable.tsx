import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@simple-module-py/ui/components/ui/table';
import { useEffect, useState } from 'react';

import { errorMessage } from '../../utils/http';
import { keys, useT } from '../../utils/i18n';
import { keilaApi } from '../../utils/keilaApi';
import type { KeilaSegment } from '../../utils/keilaTypes';

const copy = keys.newsletter.segments;

/** Read-only table of segments fetched from Keila. */
export function KeilaSegmentTable() {
  const { t } = useT();
  const [items, setItems] = useState<KeilaSegment[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const abort = new AbortController();
    keilaApi
      .listKeilaSegments(abort.signal)
      .then((res) => !abort.signal.aborted && setItems(res.items))
      .catch((e) => !abort.signal.aborted && setError(errorMessage(e, t)));
    return () => abort.abort();
  }, [t]);

  return (
    <div className="grid gap-4">
      <p className="rounded-lg border bg-muted/40 px-4 py-3 text-sm text-muted-foreground">
        {t(copy.keila_notice)}
      </p>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {!error && items === null && (
        <p className="text-sm text-muted-foreground">{t(copy.keila_loading)}</p>
      )}
      {!error && items !== null && items.length === 0 && (
        <div className="rounded-lg border border-dashed p-8 text-center">
          <p className="font-medium">{t(copy.keila_empty)}</p>
        </div>
      )}
      {!error && items !== null && items.length > 0 && (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>{t(copy.name)}</TableHead>
              <TableHead>{t(copy.keila_id)}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((segment) => (
              <TableRow key={segment.id}>
                <TableCell className="font-medium">{segment.name}</TableCell>
                <TableCell className="font-mono text-xs text-muted-foreground">
                  {segment.id}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </div>
  );
}
