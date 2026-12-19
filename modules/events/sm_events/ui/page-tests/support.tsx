/** Routed fetch with the framework's real Request/CSRF behavior intact. */
import { vi } from 'vitest';
import { act } from './test-dom';

export type Call = { url: string; method: string; body: unknown; headers: Headers };
type Handler = (call: Call) => unknown;

/** A JSON body parsed, a multipart one (an upload) kept as the raw text. */
function parseBody(raw: string, type: string | null): unknown {
  return type?.includes('multipart/form-data') ? raw : JSON.parse(raw);
}

export function stubFetch(routes: Record<string, Handler | unknown>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const request =
        input instanceof Request ? input : new Request(new URL(String(input), location.href), init);
      const url = new URL(request.url);
      const raw = await request.text();
      const call = {
        url: url.pathname + url.search,
        method: request.method,
        body: raw ? parseBody(raw, request.headers.get('content-type')) : null,
        headers: request.headers,
      };
      calls.push(call);
      const route = routes[`${call.method} ${url.pathname}`];
      if (route === undefined) throw new Error(`unrouted request: ${call.method} ${url.pathname}`);
      const result = typeof route === 'function' ? await (route as Handler)(call) : route;
      if (result instanceof Response) return result;
      return result === null ? new Response(null, { status: 204 }) : Response.json(result);
    }),
  );
  return calls;
}

export async function flush(ms = 10) {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, ms));
  });
}
