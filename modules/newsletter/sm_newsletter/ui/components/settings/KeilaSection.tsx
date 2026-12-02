import { Button } from '@simple-module-py/ui/components/ui/button';
import { Checkbox } from '@simple-module-py/ui/components/ui/checkbox';
import { Input } from '@simple-module-py/ui/components/ui/input';
import { Label } from '@simple-module-py/ui/components/ui/label';
import { NativeSelect } from '@simple-module-py/ui/components/ui/native-select';
import { useEffect, useState } from 'react';

import { codeMessage, errorMessage } from '../../utils/http';
import { keys, useT } from '../../utils/i18n';
import { keilaApi } from '../../utils/keilaApi';
import type { KeilaSender, KeilaSettings } from '../../utils/keilaTypes';
import { Field, Section } from './FormParts';
import { KeilaApiKeyField } from './KeilaApiKeyField';
import { KeilaDefaultUrlField } from './KeilaDefaultUrlField';

const MAX_URL_LEN = 2048;

interface Props {
  canWrite: boolean;
  defaultBaseUrl: string;
  onDefaultBaseUrlSaved?: (url: string) => void;
}

/** System default Keila URL and per-tenant Keila integration settings. */
export function KeilaSection({ canWrite, defaultBaseUrl, onDefaultBaseUrlSaved }: Props) {
  const { t } = useT();
  const copy = keys.newsletter.settings.keila;
  const [defaultUrl, setDefaultUrl] = useState(defaultBaseUrl);
  const [saved, setSaved] = useState<KeilaSettings | null>(null);
  const [enabled, setEnabled] = useState(false);
  const [baseUrl, setBaseUrl] = useState('');
  const [senderId, setSenderId] = useState('');
  const [hasApiKey, setHasApiKey] = useState(false);
  const [senders, setSenders] = useState<KeilaSender[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    setDefaultUrl(defaultBaseUrl);
  }, [defaultBaseUrl]);

  useEffect(() => {
    const abort = new AbortController();
    keilaApi
      .getKeilaSettings(abort.signal)
      .then((s) => {
        if (abort.signal.aborted) return;
        setSaved(s);
        setEnabled(s.enabled);
        setBaseUrl(s.base_url);
        setSenderId(s.sender_id);
        setHasApiKey(s.has_api_key);
        if (s.has_api_key) {
          keilaApi
            .listKeilaSenders(abort.signal)
            .then((res) => !abort.signal.aborted && setSenders(res.items))
            .catch(() => {});
        }
      })
      .catch((e) => !abort.signal.aborted && setLoadError(errorMessage(e, t)));
    return () => abort.abort();
  }, [t]);

  const id = (name: string) => `newsletter-keila-${name}`;
  const urlChanged = saved !== null && baseUrl !== saved.base_url;
  const busy = saving || testing || !canWrite;
  const effectiveHintUrl = defaultUrl || saved?.effective_base_url || '';

  const testConnection = async () => {
    setTesting(true);
    setError(null);
    setNotice(null);
    try {
      const res = await keilaApi.testKeilaConnection();
      if (res.ok) {
        setSenders(res.senders);
        setNotice(t(copy.test.success, { count: res.senders.length }));
      } else {
        setError(codeMessage(res.error_code, t));
      }
    } catch (e) {
      setError(errorMessage(e, t));
    } finally {
      setTesting(false);
    }
  };

  const saveKeila = async () => {
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const out = await keilaApi.updateKeilaSettings({
        enabled,
        base_url: baseUrl,
        sender_id: senderId,
      });
      const { api_key_cleared, ...next } = out;
      setSaved(next);
      setEnabled(next.enabled);
      setBaseUrl(next.base_url);
      setSenderId(next.sender_id);
      setHasApiKey(next.has_api_key);
      setNotice(api_key_cleared ? t(copy.api_key_cleared_notice) : t(copy.saved_notice));
    } catch (e) {
      setError(errorMessage(e, t));
    } finally {
      setSaving(false);
    }
  };

  const hasSelectedSender = senderId !== '' && senders.some((s) => s.id === senderId);

  return (
    <div className="grid max-w-3xl gap-6">
      <Section title={t(copy.title)}>
        <p className="text-sm text-muted-foreground">{t(copy.description)}</p>

        <KeilaDefaultUrlField
          value={defaultUrl}
          canWrite={canWrite}
          disabled={saving || testing}
          onSaved={(nextUrl, msg) => {
            const changed = nextUrl !== defaultUrl;
            const inherited = saved !== null && saved.base_url === '';
            const keyCleared = changed && inherited && saved.has_api_key;
            setDefaultUrl(nextUrl);
            onDefaultBaseUrlSaved?.(nextUrl);
            if (changed && inherited) {
              setSaved({ ...saved, effective_base_url: nextUrl, has_api_key: false });
              setHasApiKey(false);
              setSenders([]);
            }
            setError(null);
            setNotice(keyCleared ? t(copy.api_key_cleared_notice) : msg);
          }}
          onError={(msg) => {
            setNotice(null);
            setError(msg);
          }}
        />

        {loadError && (
          <p role="alert" className="text-sm text-destructive">
            {loadError}
          </p>
        )}
        {!loadError && saved === null && (
          <p className="text-sm text-muted-foreground">{t(copy.loading)}</p>
        )}

        {saved !== null && (
          <>
            <div className="flex items-center gap-2">
              <Checkbox
                id={id('enabled')}
                checked={enabled}
                disabled={busy}
                onCheckedChange={(v) => setEnabled(v === true)}
              />
              <Label htmlFor={id('enabled')}>{t(copy.enabled)}</Label>
            </div>

            <Field id={id('base-url')} label={t(copy.base_url)} hint={t(copy.base_url_hint)}>
              <Input
                id={id('base-url')}
                type="url"
                maxLength={MAX_URL_LEN}
                value={baseUrl}
                disabled={busy}
                placeholder={
                  effectiveHintUrl
                    ? t(copy.base_url_placeholder, { url: effectiveHintUrl })
                    : t(copy.base_url_placeholder_empty)
                }
                onChange={(e) => setBaseUrl(e.target.value)}
              />
            </Field>
            {urlChanged && hasApiKey && (
              <p role="alert" className="text-sm text-amber-700 dark:text-amber-400">
                {t(copy.url_change_clears_api_key)}
              </p>
            )}

            <KeilaApiKeyField
              hasApiKey={hasApiKey}
              disabled={saving || testing || urlChanged}
              canWrite={canWrite}
              onSaved={() => {
                setHasApiKey(true);
                setError(null);
                setNotice(t(copy.api_key.saved_notice));
              }}
            />

            {canWrite && (
              <div>
                <Button
                  type="button"
                  variant="outline"
                  disabled={busy || !hasApiKey}
                  onClick={() => void testConnection()}
                >
                  {testing ? t(copy.test.testing) : t(copy.test.button)}
                </Button>
              </div>
            )}

            <Field
              id={id('sender')}
              label={t(copy.sender_id)}
              hint={senders.length === 0 ? t(copy.sender_none) : undefined}
            >
              <NativeSelect
                id={id('sender')}
                value={senderId}
                disabled={busy}
                onChange={(e) => setSenderId(e.target.value)}
              >
                <option value="">{t(copy.sender_placeholder)}</option>
                {senderId && !hasSelectedSender && <option value={senderId}>{senderId}</option>}
                {senders.map((s) => (
                  <option key={s.id} value={s.id}>
                    {`${s.name} (${s.from_email})`}
                  </option>
                ))}
              </NativeSelect>
            </Field>

            {canWrite && (
              <div>
                <Button type="button" disabled={busy} onClick={() => void saveKeila()}>
                  {saving ? t(copy.saving) : t(copy.save)}
                </Button>
              </div>
            )}
          </>
        )}

        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        {notice && (
          <p role="status" className="text-sm text-muted-foreground">
            {notice}
          </p>
        )}
      </Section>
    </div>
  );
}
