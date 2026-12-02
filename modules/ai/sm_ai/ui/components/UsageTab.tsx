import { Button } from '@simple-module-py/ui/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@simple-module-py/ui/components/ui/card';
import { useCallback, useEffect, useState } from 'react';

import { loadUsage, type UsageSummaryOut, type UsageTotals } from '../utils/api';
import { keys, useT } from '../utils/i18n';

const DAY_RANGES = [7, 30, 90] as const;

function fmtNum(value: number): string {
  return value.toLocaleString();
}

function MetricCells({ row, msText }: { row: UsageTotals; msText: string }) {
  return (
    <>
      <td className="px-3 py-2 text-right tabular-nums">{fmtNum(row.calls)}</td>
      <td className="px-3 py-2 text-right tabular-nums">{fmtNum(row.input_tokens)}</td>
      <td className="px-3 py-2 text-right tabular-nums">{fmtNum(row.output_tokens)}</td>
      <td className="px-3 py-2 text-right tabular-nums">{fmtNum(row.error_calls)}</td>
      <td className="px-3 py-2 text-right tabular-nums">{msText}</td>
    </>
  );
}

function MetricHeaders({
  t,
}: {
  t: (key: string, params?: Record<string, string | number>) => string;
}) {
  const u = keys.ai.usage;
  return (
    <>
      <th className="px-3 py-2 text-right font-medium">{t(u.col_calls)}</th>
      <th className="px-3 py-2 text-right font-medium">{t(u.col_input_tokens)}</th>
      <th className="px-3 py-2 text-right font-medium">{t(u.col_output_tokens)}</th>
      <th className="px-3 py-2 text-right font-medium">{t(u.col_errors)}</th>
      <th className="px-3 py-2 text-right font-medium">{t(u.col_avg_latency)}</th>
    </>
  );
}

export function UsageTab({
  fetcher = loadUsage,
}: {
  fetcher?: (days: number) => Promise<UsageSummaryOut>;
}) {
  const { t } = useT();
  const u = keys.ai.usage;
  const [days, setDays] = useState<number>(30);
  const [data, setData] = useState<UsageSummaryOut | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchSummary = useCallback(
    async (windowDays: number) => {
      setLoading(true);
      setError(null);
      try {
        setData(await fetcher(windowDays));
      } catch (err) {
        setError((err as Error).message || t(u.load_failed));
      } finally {
        setLoading(false);
      }
    },
    [fetcher, t, u.load_failed],
  );

  useEffect(() => {
    void fetchSummary(days);
  }, [days, fetchSummary]);

  const kpis = data
    ? [
        { label: t(u.kpi_calls), value: fmtNum(data.calls) },
        { label: t(u.kpi_input_tokens), value: fmtNum(data.input_tokens) },
        { label: t(u.kpi_output_tokens), value: fmtNum(data.output_tokens) },
        { label: t(u.kpi_errors), value: fmtNum(data.error_calls) },
        {
          label: t(u.kpi_avg_latency),
          value: t(u.ms_unit, { value: fmtNum(data.avg_latency_ms) }),
        },
      ]
    : [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold">{t(u.title)}</h2>
          <p className="text-sm text-muted-foreground">{t(u.description)}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {DAY_RANGES.map((range) => (
            <Button
              key={range}
              type="button"
              size="sm"
              variant={days === range ? 'default' : 'outline'}
              disabled={loading}
              onClick={() => setDays(range)}
            >
              {t(u.range_days, { days: range })}
            </Button>
          ))}
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={loading}
            onClick={() => void fetchSummary(days)}
          >
            {t(u.refresh)}
          </Button>
        </div>
      </div>

      {error && <p className="text-sm text-destructive">{error}</p>}
      {loading && !data && <p className="text-sm text-muted-foreground">{t(u.loading)}</p>}

      {data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
            {kpis.map((kpi) => (
              <Card key={kpi.label}>
                <CardHeader className="pb-2">
                  <CardDescription>{kpi.label}</CardDescription>
                  <CardTitle className="text-2xl tabular-nums">{kpi.value}</CardTitle>
                </CardHeader>
              </Card>
            ))}
          </div>

          {data.calls === 0 ? (
            <p className="text-sm text-muted-foreground">{t(u.empty, { days })}</p>
          ) : (
            <div className="space-y-6">
              <Card>
                <CardHeader>
                  <CardTitle className="text-base">{t(u.by_source)}</CardTitle>
                </CardHeader>
                <CardContent className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-b text-muted-foreground">
                        <th className="px-3 py-2 text-left font-medium">{t(u.col_source)}</th>
                        <MetricHeaders t={t} />
                      </tr>
                    </thead>
                    <tbody>
                      {data.by_source.map((row) => (
                        <tr key={row.source} className="border-b last:border-0">
                          <td className="px-3 py-2 font-mono text-xs">{row.source || '—'}</td>
                          <MetricCells
                            row={row}
                            msText={t(u.ms_unit, { value: fmtNum(row.avg_latency_ms) })}
                          />
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle className="text-base">{t(u.by_model)}</CardTitle>
                </CardHeader>
                <CardContent className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-b text-muted-foreground">
                        <th className="px-3 py-2 text-left font-medium">{t(u.col_model)}</th>
                        <th className="px-3 py-2 text-left font-medium">{t(u.col_tier)}</th>
                        <MetricHeaders t={t} />
                      </tr>
                    </thead>
                    <tbody>
                      {data.by_model.map((row) => (
                        <tr
                          key={`${row.tier}:${row.model_name}`}
                          className="border-b last:border-0"
                        >
                          <td className="px-3 py-2 font-mono text-xs">{row.model_name || '—'}</td>
                          <td className="px-3 py-2">{row.tier}</td>
                          <MetricCells
                            row={row}
                            msText={t(u.ms_unit, { value: fmtNum(row.avg_latency_ms) })}
                          />
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle className="text-base">{t(u.by_day)}</CardTitle>
                </CardHeader>
                <CardContent className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-b text-muted-foreground">
                        <th className="px-3 py-2 text-left font-medium">{t(u.col_day)}</th>
                        <MetricHeaders t={t} />
                      </tr>
                    </thead>
                    <tbody>
                      {data.by_day.map((row) => (
                        <tr key={row.day} className="border-b last:border-0">
                          <td className="px-3 py-2 font-mono text-xs">{row.day}</td>
                          <MetricCells
                            row={row}
                            msText={t(u.ms_unit, { value: fmtNum(row.avg_latency_ms) })}
                          />
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </CardContent>
              </Card>
            </div>
          )}
        </>
      )}
    </div>
  );
}
