/** Shared helpers for surviving images UI tests. */

import { act } from './test-dom';

/** Let timers and the promise chains behind a stubbed `fetch` run to rest. */
export async function flush(ms = 0): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, ms));
  });
}
