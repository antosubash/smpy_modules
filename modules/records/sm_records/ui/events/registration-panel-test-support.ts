import { definition, field } from '../components/public_submissions/form/record-form-test-support';

export const SLUG = 'open-day';
export const props = {
  typeKey: 'regs',
  calendarSlug: 'public',
  eventSlug: SLUG,
  occurrence: '',
  locale: 'en',
};
const info = {
  title: 'Open day',
  when_text: 'Wed 1 Jul, 10:00',
  venue_name: 'Hall',
  address: null,
};
export const open = (over: Record<string, unknown> = {}) => ({
  availability: {
    state: 'open',
    seats_left: null,
    few_left: false,
    opens_at: null,
    closes_at: null,
  },
  event: info,
  definition: {
    ...definition({ kind: 'registration' as never, double_opt_in: true } as never),
    fields: [
      field('sm_name', 'text', { required: true }),
      field('sm_email', 'email', { required: true }),
    ],
    consent: null,
  },
  ...over,
});
export const view = (state: string, extra: Record<string, unknown> = {}) => ({
  availability: {
    state,
    seats_left: null,
    few_left: false,
    opens_at: null,
    closes_at: null,
    ...extra,
  },
  event: info,
  definition: null,
});
