import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@simple-module-py/ui/components/ui/card';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { Label } from '@simple-module-py/ui/components/ui/label';

import type { GuardrailValues } from '../utils/api';
import { keys, useT } from '../utils/i18n';

type GuardrailField = {
  key: keyof GuardrailValues;
  id: string;
  min: number;
  labelKey: string;
  hintKey: string;
};

const FIELDS: GuardrailField[] = [
  {
    key: 'agent_max_requests',
    id: 'ai-guardrail-max-requests',
    min: 1,
    labelKey: keys.ai.guardrails.max_requests,
    hintKey: keys.ai.guardrails.max_requests_hint,
  },
  {
    key: 'agent_max_tokens',
    id: 'ai-guardrail-max-tokens',
    min: 1,
    labelKey: keys.ai.guardrails.max_tokens,
    hintKey: keys.ai.guardrails.max_tokens_hint,
  },
  {
    key: 'agent_request_timeout_seconds',
    id: 'ai-guardrail-timeout-seconds',
    min: 1,
    labelKey: keys.ai.guardrails.timeout_seconds,
    hintKey: keys.ai.guardrails.timeout_seconds_hint,
  },
  {
    key: 'thread_retention_days',
    id: 'ai-guardrail-retention-days',
    min: 0,
    labelKey: keys.ai.guardrails.retention_days,
    hintKey: keys.ai.guardrails.retention_days_hint,
  },
  {
    key: 'usage_retention_days',
    id: 'ai-guardrail-usage-retention-days',
    min: 0,
    labelKey: keys.ai.guardrails.usage_retention_days,
    hintKey: keys.ai.guardrails.usage_retention_days_hint,
  },
  {
    key: 'max_attachment_bytes',
    id: 'ai-guardrail-max-attachment-bytes',
    min: 1,
    labelKey: keys.ai.guardrails.max_attachment_bytes,
    hintKey: keys.ai.guardrails.max_attachment_bytes_hint,
  },
  {
    key: 'max_attachments_per_turn',
    id: 'ai-guardrail-max-attachments-per-turn',
    min: 1,
    labelKey: keys.ai.guardrails.max_attachments_per_turn,
    hintKey: keys.ai.guardrails.max_attachments_per_turn_hint,
  },
];

export function GuardrailsCard({
  values,
  busy,
  onChange,
}: {
  values: GuardrailValues;
  busy: boolean;
  onChange: (next: GuardrailValues) => void;
}) {
  const { t } = useT();
  const g = keys.ai.guardrails;
  const set = (key: keyof GuardrailValues, raw: string, min: number) => {
    const parsed = Math.trunc(Number(raw));
    const clamped = Number.isFinite(parsed) ? Math.max(min, parsed) : min;
    onChange({ ...values, [key]: clamped });
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t(g.title)}</CardTitle>
        <CardDescription>{t(g.description)}</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4 sm:grid-cols-2">
        {FIELDS.map((field) => (
          <div key={field.key} className="space-y-2">
            <Label htmlFor={field.id}>{t(field.labelKey)}</Label>
            <Input
              id={field.id}
              type="number"
              min={field.min}
              value={values[field.key]}
              onChange={(e) => set(field.key, e.target.value, field.min)}
              disabled={busy}
            />
            <p className="text-xs text-muted-foreground">{t(field.hintKey)}</p>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}
