import { useT } from '@simple-module-py/i18n';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@simple-module-py/ui/components/ui/card';
import { useState } from 'react';

import { keys } from '../utils/i18n';

export interface DiagnosticsStats {
  streams: number;
  mine: number;
  by_channel: Record<string, number>;
  transport: 'in-process' | 'redis';
  caps: { per_user: number; per_tenant: number; per_ip: number };
}

const copy = keys.realtime.diagnostics;

export function StatsCard({ stats }: { stats: DiagnosticsStats }) {
  const { t } = useT();
  const [checking, setChecking] = useState(false);
  const [health, setHealth] = useState<'healthy' | 'degraded' | 'check_failed'>();
  const channels = Object.entries(stats.by_channel).sort(([a], [b]) => a.localeCompare(b));

  async function checkRedis() {
    setChecking(true);
    setHealth(undefined);
    try {
      const response = await fetch('/api/realtime/stats');
      if (!response.ok) throw new Error();
      const result: { redis_healthy?: boolean } = await response.json();
      setHealth(
        result.redis_healthy === undefined
          ? 'check_failed'
          : result.redis_healthy
            ? 'healthy'
            : 'degraded',
      );
    } catch {
      setHealth('check_failed');
    } finally {
      setChecking(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t(copy.stats.title)}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-5">
        <dl className="grid gap-4 sm:grid-cols-3">
          <div>
            <dt>{t(copy.stats.streams)}</dt>
            <dd>{stats.streams}</dd>
          </div>
          <div>
            <dt>{t(copy.stats.mine)}</dt>
            <dd>{stats.mine}</dd>
          </div>
          <div>
            <dt>{t(copy.stats.transport)}</dt>
            <dd>{t(copy.transport[stats.transport])}</dd>
          </div>
        </dl>
        {stats.transport === 'redis' && (
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="outline" disabled={checking} onClick={checkRedis}>
              {t(copy.redis.check)}
            </Button>
            {health && <span role="status">{t(copy.redis[health])}</span>}
          </div>
        )}
        <section>
          <h2 className="mb-2 font-medium">{t(copy.stats.channels)}</h2>
          {channels.length ? (
            <dl className="space-y-1">
              {channels.map(([channel, count]) => (
                <div className="flex items-center justify-between gap-4" key={channel}>
                  <dt className="break-all font-mono text-sm">{channel}</dt>
                  <dd>{count}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className="text-sm text-muted-foreground">{t(copy.stats.no_channels)}</p>
          )}
        </section>
        <section>
          <h2 className="mb-2 font-medium">{t(copy.caps.title)}</h2>
          <dl className="grid gap-4 sm:grid-cols-3">
            <div>
              <dt>{t(copy.caps.per_user)}</dt>
              <dd>{stats.caps.per_user}</dd>
            </div>
            <div>
              <dt>{t(copy.caps.per_tenant)}</dt>
              <dd>{stats.caps.per_tenant}</dd>
            </div>
            <div>
              <dt>{t(copy.caps.per_ip)}</dt>
              <dd>{stats.caps.per_ip}</dd>
            </div>
          </dl>
        </section>
      </CardContent>
    </Card>
  );
}
