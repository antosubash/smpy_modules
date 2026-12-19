/** Fixtures shared by surviving public head tests. */
import type { HeadValues } from '../public/types';

export function headValues(title: string, overrides: Partial<HeadValues> = {}): HeadValues {
  return {
    title,
    description: null,
    canonical: null,
    image: null,
    robots: null,
    feed_url: null,
    ...overrides,
  };
}
