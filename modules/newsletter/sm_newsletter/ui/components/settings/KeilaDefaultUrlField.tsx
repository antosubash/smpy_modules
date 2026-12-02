import { Button } from '@simple-module-py/ui/components/ui/button';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { useEffect, useState } from 'react';

import { api } from '../../utils/api';
import { errorMessage } from '../../utils/http';
import { keys, useT } from '../../utils/i18n';
import { Field } from './FormParts';

const MAX_URL_LEN = 2048;
const FIELD_ID = 'newsletter-keila-default-url';

interface Props {
  value: string;
  canWrite: boolean;
  disabled: boolean;
  onSaved: (url: string, notice: string) => void;
  onError: (message: string) => void;
}

/** System-wide default Keila base URL stored on global newsletter settings. */
export function KeilaDefaultUrlField({ value, canWrite, disabled, onSaved, onError }: Props) {
  const { t } = useT();
  const copy = keys.newsletter.settings.keila;
  const [url, setUrl] = useState(value);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setUrl(value);
  }, [value]);

  const save = async () => {
    setSaving(true);
    try {
      const out = await api.putSettings({ keila_default_base_url: url });
      setUrl(out.keila_default_base_url);
      onSaved(out.keila_default_base_url, t(copy.default_url_saved_notice));
    } catch (e) {
      onError(errorMessage(e, t));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Field id={FIELD_ID} label={t(copy.default_base_url)} hint={t(copy.default_base_url_hint)}>
      <div className="flex flex-wrap gap-2">
        <Input
          id={FIELD_ID}
          type="url"
          className="max-w-md"
          maxLength={MAX_URL_LEN}
          value={url}
          disabled={disabled || saving || !canWrite}
          placeholder={t(copy.default_base_url_placeholder)}
          onChange={(e) => setUrl(e.target.value)}
        />
        {canWrite && (
          <Button
            type="button"
            variant="outline"
            disabled={disabled || saving}
            onClick={() => void save()}
          >
            {saving ? t(copy.saving_default_url) : t(copy.save_default_url)}
          </Button>
        )}
      </div>
    </Field>
  );
}
