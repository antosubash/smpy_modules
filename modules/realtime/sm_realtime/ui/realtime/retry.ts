const MAX_RETRY_BASE_MS = 30_000;
const STABLE_CONNECTION_MS = 30_000;

export class RetryBackoff {
  private timer?: ReturnType<typeof setTimeout>;
  private attempt = 0;

  constructor(private readonly random: () => number = Math.random) {}

  get pending(): boolean {
    return this.timer !== undefined;
  }

  resetIfStable(openedAt: number | undefined): void {
    if (openedAt !== undefined && performance.now() - openedAt >= STABLE_CONNECTION_MS) {
      this.attempt = 0;
    }
  }

  schedule(callback: () => void): void {
    this.cancel();
    const base = Math.min(MAX_RETRY_BASE_MS, 1000 * 2 ** this.attempt);
    this.attempt += 1;
    const delay = base * (0.5 + this.random());
    this.timer = setTimeout(() => {
      this.timer = undefined;
      callback();
    }, delay);
  }

  cancel(): void {
    clearTimeout(this.timer);
    this.timer = undefined;
  }

  reset(): void {
    this.cancel();
    this.attempt = 0;
  }
}
