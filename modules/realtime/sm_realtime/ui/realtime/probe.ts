export type PauseReason = 'auth' | 'empty';
export type ClosedProbeResult = PauseReason | 'retry';

export type StreamProbe = (url: string, signal: AbortSignal) => Promise<ClosedProbeResult>;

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
  private token = 0;

  constructor(private readonly probe: StreamProbe = probeStreamStatus) {}

  run(url: string, onPause: (reason: PauseReason) => void): void {
    this.cancel();
    const token = this.token;
    const controller = new AbortController();
    this.controller = controller;
    void this.probe(url, controller.signal).then((result) => {
      if (token !== this.token || result === 'retry') return;
      this.controller = undefined;
      onPause(result);
    });
  }

  cancel(): void {
    this.token += 1;
    this.controller?.abort();
    this.controller = undefined;
  }
}
