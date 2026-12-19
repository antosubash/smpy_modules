// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest';

describe('loadCaptcha', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.head.innerHTML = '';
    delete (window as unknown as Record<string, unknown>).turnstile;
    delete (window as unknown as Record<string, unknown>).hcaptcha;
    vi.resetModules();
  });

  it('creates a dynamic script and copies the page CSP nonce when present', async () => {
    const existing = document.createElement('script');
    existing.setAttribute('nonce', 'req-nonce-123');
    document.head.appendChild(existing);

    let injected: HTMLScriptElement | null = null;
    vi.spyOn(document.head, 'appendChild').mockImplementation((node) => {
      injected = node as HTMLScriptElement;
      return node;
    });

    const { loadCaptcha } = await import('./CaptchaWidget');
    const pending = loadCaptcha('turnstile');

    expect(injected).not.toBeNull();
    const script = injected as unknown as HTMLScriptElement;
    expect(script.src).toContain('challenges.cloudflare.com');
    expect(script.async).toBe(true);
    expect(script.nonce || script.getAttribute('nonce')).toBe('req-nonce-123');

    const fakeApi = { render: vi.fn(() => 'w1') };
    (window as unknown as Record<string, unknown>).turnstile = fakeApi;
    script.onload?.(new Event('load'));
    await expect(pending).resolves.toBe(fakeApi);
  });

  it('omits nonce when no nonce script is on the page', async () => {
    let injected: HTMLScriptElement | null = null;
    vi.spyOn(document.head, 'appendChild').mockImplementation((node) => {
      injected = node as HTMLScriptElement;
      return node;
    });

    const { loadCaptcha } = await import('./CaptchaWidget');
    const pending = loadCaptcha('hcaptcha');

    expect(injected).not.toBeNull();
    const script = injected as unknown as HTMLScriptElement;
    expect(script.src).toContain('hcaptcha.com');
    expect(script.getAttribute('nonce')).toBeNull();

    const fakeApi = { render: vi.fn(() => 'w2') };
    (window as unknown as Record<string, unknown>).hcaptcha = fakeApi;
    script.onload?.(new Event('load'));
    await expect(pending).resolves.toBe(fakeApi);
  });
});
