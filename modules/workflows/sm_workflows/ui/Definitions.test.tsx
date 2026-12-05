// @vitest-environment happy-dom
import { updateI18n } from '@simple-module-py/i18n';
import { afterEach, describe, expect, it, vi } from 'vitest';
import de from '../locales/de.json';
import type { DefinitionRow, DefinitionsProps } from './utils/types';

vi.mock('@inertiajs/react', async () => (await import('./page-test-support')).inertiaMock());
vi.mock('@simple-module-py/ui/layouts/AuthenticatedLayout', () => ({
  AuthenticatedLayout: ({ children }: { children: unknown }) => children,
}));

const { mount } = await import('./page-test-support');
const { default: Definitions } = await import('../pages/Definitions');

const ROW: DefinitionRow = {
  name: 'demo.approval',
  version: 3,
  previous_versions: [1, 2],
  input_model: 'ApprovalInput',
  counts: { completed: 4, failed: 1 },
  stuck: 2,
  last_failure: { run_id: 'r9', at: '2026-12-04T10:00:00+00:00', message: 'boom' },
};

function props(overrides: Partial<DefinitionsProps> = {}): DefinitionsProps {
  return { definitions: [ROW], orphans: [], ...overrides };
}

function flat(node: Record<string, unknown>, prefix: string, out: Record<string, string> = {}) {
  for (const [name, value] of Object.entries(node)) {
    if (typeof value === 'string') out[`${prefix}.${name}`] = value;
    else flat(value as Record<string, unknown>, `${prefix}.${name}`, out);
  }
  return out;
}

afterEach(() => {
  updateI18n({ locale: 'en', messages: {} });
  document.body.innerHTML = '';
});

describe('Definitions', () => {
  it('shows a definition with versions, counts, last failure and a runs link', async () => {
    const view = await mount(<Definitions {...props()} />);
    const text = view.host.textContent ?? '';
    expect(text).toContain('demo.approval');
    expect(text).toContain('v3');
    expect(text).toContain('v1, v2');
    expect(text).toContain('ApprovalInput');
    expect(text).toContain('Completed');
    expect(text).toContain('Failed');
    expect(text).not.toContain('Pending');
    expect(text).toContain('Stuck 2');
    expect(text).toContain('boom');
    expect(view.host.querySelector('a[href="/admin/workflows/r9"]')).not.toBeNull();
    expect(
      view.host.querySelector('a[href="/admin/workflows/?name=demo.approval"]'),
    ).not.toBeNull();
    expect(text).not.toContain('Not registered');
    view.unmount();
  });

  it('shows dashes and zero-run text for a definition with no history', async () => {
    const idle: DefinitionRow = {
      ...ROW,
      name: 'a b',
      previous_versions: [],
      counts: {},
      stuck: 0,
      last_failure: null,
    };
    const view = await mount(<Definitions {...props({ definitions: [idle] })} />);
    const text = view.host.textContent ?? '';
    expect(text).toContain('—');
    expect(text).toContain('No runs');
    expect(view.host.querySelector('a[href="/admin/workflows/?name=a%20b"]')).not.toBeNull();
    view.unmount();
  });

  it('lists unregistered names in a second table', async () => {
    const orphans = [{ name: 'gone.flow', counts: { failed: 2 }, stuck: 0 }];
    const view = await mount(<Definitions {...props({ orphans })} />);
    expect(view.host.textContent).toContain('Not registered');
    expect(view.host.textContent).toContain('gone.flow');
    expect(view.host.querySelector('a[href="/admin/workflows/?name=gone.flow"]')).not.toBeNull();
    view.unmount();
  });

  it('shows the empty state', async () => {
    const view = await mount(<Definitions {...props({ definitions: [] })} />);
    expect(view.host.textContent).toContain('No workflow definitions are registered.');
    view.unmount();
  });

  it('speaks German', async () => {
    updateI18n({ locale: 'de', messages: flat(de, 'workflows') });
    const view = await mount(<Definitions {...props()} />);
    expect(view.host.textContent).toContain('Workflow-Definitionen');
    expect(view.host.textContent).toContain('Läufe ansehen');
    view.unmount();
  });
});
