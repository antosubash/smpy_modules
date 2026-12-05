// @vitest-environment happy-dom
import { updateI18n } from '@simple-module-py/i18n';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { mount, settle, setValue } from '../../../page-tests/test-dom';
import { loadCatalogue } from '../../../utils/PageLocale';
import { definition, field, input, send, server } from './record-form-test-support';

vi.mock('@simple-module-py/pagebuilder', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  Section: ({ children }: { children: unknown }) => <section>{children as never}</section>,
}));

// The provider's script cannot load here: a stand-in widget hands over a
// response at once (unless a test sets `widget.token` to '').
const widget = vi.hoisted(() => ({ token: 'cap-token' }));
vi.mock('./CaptchaWidget', async () => {
  const { useEffect } = await import('react');
  return {
    CaptchaWidget: ({ round, onToken }: { round: number; onToken: (t: string) => void }) => {
      useEffect(() => {
        if (widget.token) onToken(widget.token);
      }, [round, onToken]);
      return <div data-testid="records-form-captcha" data-round={round} />;
    },
  };
});

const { RecordFormRender } = await import('./RecordFormRender');

function block(extra: Record<string, unknown> = {}) {
  return (
    <RecordFormRender
      id="RecordForm-abc"
      typeKey="contact"
      title="Write to us"
      intro=""
      submitLabel=""
      successTitle=""
      successBody=""
      labels={[]}
      kindHint=""
      {...extra}
    />
  );
}

beforeAll(() => loadCatalogue('de'));

beforeEach(() => {
  document.documentElement.lang = 'en';
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.documentElement.lang = '';
  updateI18n({ locale: 'en', messages: {} });
});

describe('RecordFormRender', () => {
  it('renders the live definition: one labelled input per field, the server consent, a hidden trap', async () => {
    const calls = server({ status: 200, body: definition() });
    const view = await mount(block());
    await settle();
    expect(calls[0].url).toBe('/api/records/submissions/contact?locale=en');
    for (const key of ['name', 'email', 'age', 'message', 'topic', 'news']) {
      const el = input(view, key);
      expect(el, key).not.toBeNull();
      const label = view.find(`label[for="${el?.id}"]`);
      expect(label?.textContent).toContain(`${key} label`);
    }
    expect(input(view, 'email')?.getAttribute('type')).toBe('email');
    expect(input(view, 'name')?.getAttribute('aria-required')).toBe('true');
    expect(view.find('[data-testid="records-form-consent"]')?.textContent).toContain(
      'I agree to be contacted.',
    );
    const trap = view.find<HTMLInputElement>('input[name="website"]');
    expect(trap?.tabIndex).toBe(-1);
    expect(trap?.closest('[aria-hidden="true"]')).not.toBeNull();
    await view.unmount();
  });

  it('checks required fields and consent before sending, and says so per field', async () => {
    const calls = server({ status: 200, body: definition() });
    const view = await mount(block());
    await settle();
    await send(view);
    expect(calls).toHaveLength(1);
    expect(view.find('[role="alert"]')?.textContent).toContain(
      'Please check the highlighted fields.',
    );
    expect(input(view, 'name')?.getAttribute('aria-invalid')).toBe('true');
    const describedBy = input(view, 'name')?.getAttribute('aria-describedby') ?? '';
    expect(document.getElementById(describedBy)?.textContent).toBe('Please fill in this field.');
    expect(view.host.textContent).toContain('Please tick this box to continue.');
    await view.unmount();
  });

  it('a form not accepting submissions is unavailable; no type is a placeholder', async () => {
    server({ status: 404, body: { detail: 'not found' } });
    const view = await mount(block());
    await settle();
    expect(view.find('[data-testid="records-form-unavailable"]')?.textContent).toContain(
      "isn't available",
    );
    await view.render(block({ typeKey: '' }));
    expect(view.find('[data-testid="records-form-placeholder"]')).not.toBeNull();
    await view.unmount();
  });

  it('in the editor it shows the live form with its submit disabled', async () => {
    const calls = server({ status: 200, body: definition() });
    const view = await mount(block({ puck: { isEditing: true } }));
    await settle();
    const button = view.find<HTMLButtonElement>('button[type="submit"]');
    expect(button?.disabled).toBe(true);
    expect(view.host.textContent).toContain('Submits on the published page.');
    expect(calls).toHaveLength(1);
    await view.unmount();
  });

  it('a page label override replaces the type label; a newsletter says subscribe', async () => {
    server({
      status: 200,
      body: definition({
        kind: 'subscription',
        consent: null,
        fields: [field('sm_email', 'email', { required: true })],
      }),
    });
    const view = await mount(
      block({ labels: [{ field: 'sm_email', label: 'Ihre E-Mail', help: 'Nur dafür.' }] }),
    );
    await settle();
    expect(view.find('[data-testid="records-form-field-sm_email"]')?.textContent).toContain(
      'Ihre E-Mail',
    );
    expect(view.host.textContent).toContain('Nur dafür.');
    expect(view.find('button[type="submit"]')?.textContent).toBe('Subscribe');
    await view.unmount();
  });

  it('a CAPTCHA named by the definition is rendered, and its response sent', async () => {
    const calls = server(
      {
        status: 200,
        body: definition({ captcha: { provider: 'turnstile', site_key: 'k' }, consent: null }),
      },
      { status: 400, body: { code: 'captcha_failed' } },
    );
    const view = await mount(block());
    await settle();
    expect(view.find('[data-testid="records-form-captcha"]')).not.toBeNull();
    await setValue(input(view, 'name') as HTMLInputElement, 'Ada');
    await setValue(input(view, 'email') as HTMLInputElement, 'ada@example.org');
    await send(view);
    expect(JSON.parse(String(calls[1].init?.body))).toHaveProperty('captcha_response', 'cap-token');
    expect(view.find('[role="alert"]')?.textContent).toContain('security check');
    await view.unmount();
  });

  it('a form loaded before the CAPTCHA was turned on fetches the one that names it', async () => {
    server(
      { status: 200, body: definition({ consent: null }) },
      { status: 400, body: { code: 'captcha_failed' } },
      {
        status: 200,
        body: definition({ captcha: { provider: 'hcaptcha', site_key: 'k' }, consent: null }),
      },
    );
    const view = await mount(block());
    await settle();
    expect(view.find('[data-testid="records-form-captcha"]')).toBeNull();
    await setValue(input(view, 'name') as HTMLInputElement, 'Ada');
    await setValue(input(view, 'email') as HTMLInputElement, 'ada@example.org');
    await send(view);
    await settle();
    expect(view.find('[data-testid="records-form-captcha"]')).not.toBeNull();
    expect((input(view, 'name') as HTMLInputElement).value).toBe('Ada');
    await view.unmount();
  });

  it('an unfinished CAPTCHA is asked for before anything is sent', async () => {
    widget.token = '';
    try {
      const calls = server({
        status: 200,
        body: definition({ captcha: { provider: 'turnstile', site_key: 'k' }, consent: null }),
      });
      const view = await mount(block());
      await settle();
      await setValue(input(view, 'name') as HTMLInputElement, 'Ada');
      await setValue(input(view, 'email') as HTMLInputElement, 'ada@example.org');
      await send(view);
      expect(calls).toHaveLength(1);
      expect(view.find('[role="alert"]')?.textContent).toContain('security check');
      await view.unmount();
    } finally {
      widget.token = 'cap-token';
    }
  });

  it('speaks the page language rather than the visitor console language on public pages (#488)', async () => {
    // Console is German, page is English -> English form strings. Public pages
    // mark the shell's own locale with data-shell-lang (pagebuilder html_lang.py),
    // which keeps updateI18n from rewriting <html lang> (framework 0.0.53, #1381).
    document.documentElement.lang = 'en';
    document.documentElement.dataset.shellLang = 'de';
    updateI18n({
      locale: 'de',
      messages: {
        'records.public_submissions.form.submit': 'Senden',
        'records.public_submissions.form.honeypot': 'Dieses Feld leer lassen',
      },
    });
    const enCalls = server({ status: 200, body: definition() });
    const enView = await mount(block());
    await settle();
    expect(enCalls[0].url).toBe('/api/records/submissions/contact?locale=en');
    expect(enView.host.textContent).toContain('Leave this field empty');
    expect(enView.find('button[type="submit"]')?.textContent).toBe('Send');
    await enView.unmount();

    // Console is English, page is German -> German form strings.
    document.documentElement.lang = 'de';
    document.documentElement.dataset.shellLang = 'en';
    updateI18n({ locale: 'en', messages: {} });
    const deCalls = server({ status: 200, body: definition() });
    const deView = await mount(block());
    await settle();
    expect(deCalls[0].url).toBe('/api/records/submissions/contact?locale=de');
    expect(deView.host.textContent).toContain('Dieses Feld leer lassen');
    expect(deView.find('button[type="submit"]')?.textContent).toBe('Senden');
    await deView.unmount();
    delete document.documentElement.dataset.shellLang;
  });
});
