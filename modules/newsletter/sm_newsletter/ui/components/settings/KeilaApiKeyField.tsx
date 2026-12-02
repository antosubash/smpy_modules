import { Badge } from '@simple-module-py/ui/components/ui/badge';
import { Button } from '@simple-module-py/ui/components/ui/button';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { Label } from '@simple-module-py/ui/components/ui/label';
import { useState } from 'react';

import { errorMessage } from '../../utils/http';
import { keys, useT } from '../../utils/i18n';
import { keilaApi } from '../../utils/keilaApi';

const API_KEY_ID = 'newsletter-keila-api-key';
const MAX_API_KEY_LEN = 1024;

interface Props {
  hasApiKey: boolean;
  disabled: boolean;
  canWrite: boolean;
  onSaved: () => void;
}

/** Write-only Keila API key field: never pre-fills or exposes the secret. */
export function KeilaApiKeyField({ hasApiKey, disabled, canWrite, onSaved }: Props) {
  const { t } = useT();
  const copy = keys.newsletter.settings.keila.api_key;
  const [value, setValue] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async () => {
    setPending(true);
    setError(null);
    try {
      await keilaApi.setKeilaApiKey(value);
      setValue('');
      onSaved();
    } catch (e) {
      setError(errorMessage(e, t));
    } finally {
      setPending(false);
    }
  };

  return (
    <div className="grid gap-2">
      <div className="flex items-center gap-2">
        <Label htmlFor={API_KEY_ID}>{t(copy.label)}</Label>
        {hasApiKey && <Badge variant="secondary">{t(copy.saved)}</Badge>}
      </div>
      <div className="flex flex-wrap gap-2">
        <Input
          id={API_KEY_ID}
          type="password"
          className="max-w-sm"
          autoComplete="new-password"
          maxLength={MAX_API_KEY_LEN}
          value={value}
          disabled={disabled || !canWrite || pending}
          placeholder={t(copy.placeholder)}
          onChange={(e) => setValue(e.target.value)}
        />
        {canWrite && (
          <Button
            type="button"
            variant="outline"
            disabled={disabled || pending || value.trim() === ''}
            onClick={() => void save()}
          >
            {pending ? t(copy.saving) : t(copy.save)}
          </Button>
        )}
      </div>
      <p className="text-sm text-muted-foreground">
        {hasApiKey ? t(copy.saved) : t(copy.not_saved)}
        {canWrite && hasApiKey ? ` ${t(copy.replace_hint)}` : ''}
      </p>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}
