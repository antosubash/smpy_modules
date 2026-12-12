// @vitest-environment happy-dom
import type { RealtimeStatus } from '@simple-module-py/realtime';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FALLBACK_POLL_MS, RECORDS_TYPE_CHANNEL } from '../../hooks/useRecordsRealtime';
import { act, mount } from '../../page-tests/test-dom';
import type { TypeRead } from '../../utils/types';

const reloadMock = vi.fn();
const useRealtimeMock = vi.fn();
let realtimeStatus: RealtimeStatus = 'idle';

vi.mock('@inertiajs/react', () => ({
  router: { reload: (...args: unknown[]) => reloadMock(...args) },
}));
vi.mock('@simple-module-py/realtime', () => ({
  useRealtime: (opts: unknown) => {
    useRealtimeMock(opts);
    return { status: realtimeStatus };
  },
}));
vi.mock('../../utils/api', () => ({
  reindexType: vi.fn().mockResolvedValue(undefined),
}));

const { ReindexStatus } = await import('./ReindexStatus');

function RerenderHarness({
  type,
  registerBump,
}: {
  type: TypeRead;
  registerBump: (fn: () => void) => void;
}) {
  const [, setTick] = useState(0);
  registerBump(() => setTick((n) => n + 1));
  return <ReindexStatus type={type} />;
}

function makeType(reindex_pending: Record<string, string> = {}): TypeRead {
  return {
    key: 'book',
    label: 'Book',
    label_plural: 'Books',
    description: null,
    icon: null,
    fields: [],
    schema_version: 1,
    version: 1,
    display_field: null,
    slug_field: null,
    is_public: false,
    allowed_roles: [],
    collection: null,
    record_count: 0,
    trashed_record_count: 0,
    invalid_record_count: 0,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: null,
    reindex_pending,
    translatable: false,
    show_in_menu: false,
    public_submissions: null,
  };
}

describe('ReindexStatus — realtime invalidation with slow-poll fallback', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    reloadMock.mockReset();
    useRealtimeMock.mockReset();
    realtimeStatus = 'idle';
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('renders nothing and does not subscribe when nothing is pending', async () => {
    const view = await mount(<ReindexStatus type={makeType({})} />);
    expect(view.find('[data-testid="records-reindex-status"]')).toBeNull();
    expect(useRealtimeMock).not.toHaveBeenCalled();
    vi.advanceTimersByTime(FALLBACK_POLL_MS * 3);
    expect(reloadMock).not.toHaveBeenCalled();
    await view.unmount();
  });

  it('subscribes via useRealtime, reconciles once on open, and skips polling while open', async () => {
    realtimeStatus = 'connecting';
    const pendingType = makeType({ title: '2026-01-01T00:00:00Z' });
    let bump = () => {};
    const view = await mount(
      <RerenderHarness
        type={pendingType}
        registerBump={(fn) => {
          bump = fn;
        }}
      />,
    );
    expect(view.find('[data-testid="records-reindex-status"]')).not.toBeNull();
    expect(useRealtimeMock).toHaveBeenCalledWith({
      channel: RECORDS_TYPE_CHANNEL,
      key: 'book',
      only: ['type'],
    });
    expect(reloadMock).not.toHaveBeenCalled();

    // Stream opens after a fast rebuild may have already finished: one catch-up reload fires.
    realtimeStatus = 'open';
    await act(async () => {
      bump();
    });
    expect(reloadMock).toHaveBeenCalledTimes(1);
    expect(reloadMock).toHaveBeenCalledWith({ only: ['type'] });

    // While open, no further polling occurs.
    vi.advanceTimersByTime(FALLBACK_POLL_MS * 3);
    expect(reloadMock).toHaveBeenCalledTimes(1);
    await view.unmount();
  });

  it('falls back to slow polling when the realtime prop is absent (idle)', async () => {
    realtimeStatus = 'idle';
    const view = await mount(<ReindexStatus type={makeType({ '*': '2026-01-01T00:00:00Z' })} />);
    vi.advanceTimersByTime(FALLBACK_POLL_MS - 1);
    expect(reloadMock).not.toHaveBeenCalled();
    await act(async () => {
      vi.advanceTimersByTime(1);
    });
    expect(reloadMock).toHaveBeenCalledTimes(1);
    expect(reloadMock).toHaveBeenCalledWith({ only: ['type'] });
    await view.unmount();
  });

  it('falls back to slow polling when the realtime stream is closed', async () => {
    realtimeStatus = 'closed';
    const view = await mount(<ReindexStatus type={makeType({ author: '2026-01-01T00:00:00Z' })} />);
    await act(async () => {
      vi.advanceTimersByTime(FALLBACK_POLL_MS * 2);
    });
    expect(reloadMock).toHaveBeenCalledTimes(2);
    await view.unmount();
  });
});
