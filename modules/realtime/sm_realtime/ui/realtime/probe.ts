export type PauseReason = 'auth' | 'empty';
export type ClosedProbeResult = PauseReason | 'retry';

export type StreamProbe = (
  url: string,
  signal: AbortSignal,
) => ClosedProbeResult | Promise<ClosedProbeResult>;

const PROBE_TIMEOUT_MS = 5_000;

export async function probeStreamStatus(
  url: string,
  signal: AbortSignal,
  fetchImpl: typeof fetch | undefined = globalThis.fetch,
): Promise<ClosedProbeResult> {
  if (!fetchImpl) return 'retry';
  try {
    const response = await fetchImpl(url, {
      method: 'HEAD',
      credentials: 'same-origin',
      signal,
    });
    if (response.status === 401) return 'auth';
    if (response.status === 204) return 'empty';
    return 'retry';
  } catch {
    return 'retry';
  }
}

export class StreamErrorProbe {
  private controller?: AbortController;
  private timeout?: ReturnType<typeof setTimeout>;
  private activeUrl?: string;

  constructor(private readonly probe: StreamProbe = probeStreamStatus) {}

  get pending(): boolean {
    return this.controller !== undefined;
  }

  get url(): string | undefined {
    return this.activeUrl;
  }

  run(url: string, onSettled: (result: ClosedProbeResult) => void): void {
    this.cancel();
    const controller = new AbortController();
    this.controller = controller;
    this.activeUrl = url;
    const finish = (result: ClosedProbeResult) => {
      if (this.controller !== controller) return;
      clearTimeout(this.timeout);
      this.timeout = undefined;
      this.controller = undefined;
      this.activeUrl = undefined;
      onSettled(result);
    };
    const pending = this.probe(url, controller.signal);
    if (typeof pending === 'string') {
      finish(pending);
      return;
    }
    this.timeout = setTimeout(() => {
      controller.abort();
      finish('retry');
    }, PROBE_TIMEOUT_MS);
    void pending.then(
      (result) => {
        if (!controller.signal.aborted) finish(result);
      },
      () => {
        if (!controller.signal.aborted) finish('retry');
      },
    );
  }

  cancel(): void {
    clearTimeout(this.timeout);
    this.timeout = undefined;
    const controller = this.controller;
    this.controller = undefined;
    this.activeUrl = undefined;
    controller?.abort();
  }
}
