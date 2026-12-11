export class FakeEventSource extends EventTarget {
  static instances: FakeEventSource[] = [];
  static CLOSED = 2;
  readyState = 0;
  onerror?: () => void;

  static latest(): FakeEventSource {
    const source = FakeEventSource.instances.at(-1);
    if (!source) throw new Error('Expected an EventSource connection');
    return source;
  }

  constructor(readonly url: string) {
    super();
    FakeEventSource.instances.push(this);
  }

  close() {
    this.readyState = FakeEventSource.CLOSED;
  }

  emit(event: string, data?: unknown) {
    this.dispatchEvent(new MessageEvent(event, { data: JSON.stringify(data) }));
  }
}

export const EventSourceImpl = FakeEventSource as unknown as typeof EventSource;
