/** Fixtures shared by surviving calendar extension tests. */
import type { Occurrence } from '../utils/types-events';

export function occurrence(overrides: Partial<Occurrence> = {}): Occurrence {
  return {
    source: 'events',
    key: 'e1:0',
    calendar_id: 'c1',
    start: '2026-03-23T09:00:00Z',
    end: '2026-03-23T10:00:00Z',
    all_day: false,
    timezone: 'Europe/Vienna',
    start_date: null,
    end_date: null,
    title: 'Planning',
    lang: 'en',
    color: '#2563eb',
    url: '/admin/events/edit/e1',
    status: 'confirmed',
    type: 'event',
    editable: true,
    event_id: 'e1',
    original_start: null,
    event_status: 'published',
    ...overrides,
  };
}
