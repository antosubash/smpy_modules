// @vitest-environment happy-dom
import { act, createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import en from '../../../locales/en.json';
import { api } from '../../utils/api';
import { keilaApi } from '../../utils/keilaApi';
import type { KeilaSender, KeilaSettings } from '../../utils/keilaTypes';
import { KeilaSection } from './KeilaSection';

vi.mock('../../utils/api', async (original) => ({
  ...(await original<typeof import('../../utils/api')>()),
  api: { putSettings: vi.fn() },
}));

vi.mock('../../utils/keilaApi', () => ({
  keilaApi: {
    getKeilaSettings: vi.fn(),
    updateKeilaSettings: vi.fn(),
    setKeilaApiKey: vi.fn(),
    testKeilaConnection: vi.fn(),
    listKeilaSenders: vi.fn(),
    listKeilaSegments: vi.fn(),
  },
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const copy = en.settings.keila;

const INITIAL_KEILA: KeilaSettings = {
  enabled: true,
  base_url: 'https://keila.tenant.example',
  effective_base_url: 'https://keila.tenant.example',
  has_api_key: true,
  sender_id: 'snd_1',
};

const SENDERS: KeilaSender[] = [
  { id: 'snd_1', name: 'Main', from_email: 'news@example.org', from_name: 'News' },
  { id: 'snd_2', name: 'Alerts', from_email: 'alerts@example.org', from_name: null },
];

function typeInto(el: HTMLInputElement, value: string) {
  const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
  set?.call(el, value);
  el.dispatchEvent(new Event('input', { bubbles: true }));
}

describe('KeilaSection', () => {
  let root: ReturnType<typeof createRoot>;

  beforeEach(() => {
    vi.mocked(api.putSettings).mockReset();
    vi.mocked(keilaApi.getKeilaSettings).mockReset().mockResolvedValue(INITIAL_KEILA);
    vi.mocked(keilaApi.updateKeilaSettings).mockReset();
    vi.mocked(keilaApi.setKeilaApiKey).mockReset();
    vi.mocked(keilaApi.testKeilaConnection).mockReset();
    vi.mocked(keilaApi.listKeilaSenders).mockReset().mockResolvedValue({ items: SENDERS });
  });

  afterEach(() => {
    act(() => root.unmount());
    document.body.innerHTML = '';
  });

  async function render(props: {
    canWrite: boolean;
    defaultBaseUrl?: string;
    onDefaultBaseUrlSaved?: (url: string) => void;
  }) {
    root = createRoot(document.body.appendChild(document.createElement('div')));
    await act(async () =>
      root.render(
        createElement(KeilaSection, {
          canWrite: props.canWrite,
          defaultBaseUrl: props.defaultBaseUrl ?? 'https://keila.default.example',
          onDefaultBaseUrlSaved: props.onDefaultBaseUrlSaved,
        }),
      ),
    );
  }

  const field = (label: string) =>
    [...document.querySelectorAll('input')].find(
      (i) => document.querySelector(`label[for="${i.id}"]`)?.textContent === label,
    ) as HTMLInputElement;
  const button = (label: string) =>
    [...document.querySelectorAll('button')].find((b) => b.textContent === label);

  it('saves the system default Keila URL', async () => {
    const onDefaultBaseUrlSaved = vi.fn();
    vi.mocked(api.putSettings).mockResolvedValue({
      transport: 'smtp',
      smtp_host: '',
      smtp_port: 587,
      smtp_security: 'starttls',
      smtp_username: '',
      has_password: false,
      from_address: '',
      from_name: '',
      reply_to: '',
      daily_limit: 1000,
      per_minute_limit: 60,
      tracking_opens: false,
      tracking_clicks: false,
      physical_address: '',
      test_send_extra_recipients: [],
      keila_default_base_url: 'https://keila.new.example',
      password_cleared: false,
    });
    await render({ canWrite: true, onDefaultBaseUrlSaved });
    await act(async () => typeInto(field(copy.default_base_url), 'https://keila.new.example'));
    await act(async () => button(copy.save_default_url)?.click());
    expect(api.putSettings).toHaveBeenCalledWith({
      keila_default_base_url: 'https://keila.new.example',
    });
    expect(onDefaultBaseUrlSaved).toHaveBeenCalledWith('https://keila.new.example');
    expect(document.body.textContent).toContain(copy.default_url_saved_notice);
  });

  it('warns before changing the Keila URL when an API key is saved', async () => {
    await render({ canWrite: true });
    expect(document.body.textContent).not.toContain(copy.url_change_clears_api_key);
    await act(async () => typeInto(field(copy.base_url), 'https://other.keila.example'));
    expect(document.body.textContent).toContain(copy.url_change_clears_api_key);
  });

  it('saves the API key write-only without exposing it in the DOM', async () => {
    vi.mocked(keilaApi.setKeilaApiKey).mockResolvedValue({ has_api_key: true });
    await render({ canWrite: true });
    const input = field(copy.api_key.label);
    expect(input.type).toBe('password');
    expect(input.value).toBe('');
    await act(async () => typeInto(input, 'keila-secret-token'));
    await act(async () => button(copy.api_key.save)?.click());
    expect(keilaApi.setKeilaApiKey).toHaveBeenCalledWith('keila-secret-token');
    expect(input.value).toBe('');
    expect(document.body.innerHTML).not.toContain('keila-secret-token');
    expect(document.body.textContent).toContain(copy.api_key.saved_notice);
  });

  it('tests connection and populates senders on success', async () => {
    vi.mocked(keilaApi.listKeilaSenders).mockResolvedValue({ items: [] });
    vi.mocked(keilaApi.testKeilaConnection).mockResolvedValue({
      ok: true,
      senders: SENDERS,
      error_code: null,
    });
    await render({ canWrite: true });
    await act(async () => button(copy.test.button)?.click());
    expect(keilaApi.testKeilaConnection).toHaveBeenCalled();
    expect(document.body.textContent).toContain('Connected to Keila (2 senders found).');
    expect(document.body.textContent).toContain('Alerts (alerts@example.org)');
  });

  it('shows translated error when test connection fails', async () => {
    vi.mocked(keilaApi.testKeilaConnection).mockResolvedValue({
      ok: false,
      senders: [],
      error_code: 'keila_auth_failed',
    });
    await render({ canWrite: true });
    await act(async () => button(copy.test.button)?.click());
    expect(document.body.textContent).toContain(en.errors.keila_auth_failed);
  });

  it('saves Keila settings and shows api_key_cleared notice', async () => {
    vi.mocked(keilaApi.updateKeilaSettings).mockResolvedValue({
      ...INITIAL_KEILA,
      base_url: 'https://other.keila.example',
      effective_base_url: 'https://other.keila.example',
      has_api_key: false,
      api_key_cleared: true,
    });
    await render({ canWrite: true });
    await act(async () => typeInto(field(copy.base_url), 'https://other.keila.example'));
    await act(async () => button(copy.save)?.click());
    expect(keilaApi.updateKeilaSettings).toHaveBeenCalledWith({
      enabled: true,
      base_url: 'https://other.keila.example',
      sender_id: 'snd_1',
    });
    expect(document.body.textContent).toContain(copy.api_key_cleared_notice);
    expect(document.body.textContent).toContain(copy.api_key.not_saved);
  });

  it('clears saved API key state when default URL changes for an inheriting tenant', async () => {
    vi.mocked(keilaApi.getKeilaSettings).mockResolvedValue({
      ...INITIAL_KEILA,
      base_url: '',
      has_api_key: true,
    });
    vi.mocked(api.putSettings).mockResolvedValue({
      transport: 'smtp',
      smtp_host: 'smtp.example.org',
      smtp_port: 587,
      smtp_security: 'starttls',
      smtp_username: '',
      has_password: false,
      from_address: 'news@example.org',
      from_name: 'News',
      reply_to: '',
      daily_limit: 9500,
      per_minute_limit: 30,
      tracking_opens: true,
      tracking_clicks: true,
      physical_address: '1 Main St',
      test_send_extra_recipients: [],
      keila_default_base_url: 'https://new-keila.example',
      password_cleared: false,
    });
    await render({ canWrite: true });
    await act(async () => typeInto(field(copy.default_base_url), 'https://new-keila.example'));
    await act(async () => button(copy.save_default_url)?.click());
    expect(document.body.textContent).toContain(copy.api_key_cleared_notice);
    expect(document.body.textContent).toContain(copy.api_key.not_saved);
  });

  it('disables inputs and hides write actions when read-only', async () => {
    await render({ canWrite: false });
    for (const el of document.querySelectorAll('input, select')) {
      expect((el as HTMLInputElement).disabled).toBe(true);
    }
    expect(button(copy.save)).toBeUndefined();
    expect(button(copy.api_key.save)).toBeUndefined();
    expect(button(copy.test.button)).toBeUndefined();
  });
});
