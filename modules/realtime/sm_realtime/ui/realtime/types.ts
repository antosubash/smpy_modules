import type { InvalidateEvent } from './events';
import type { StreamProbe } from './probe';

export type RealtimeStatus = 'idle' | 'connecting' | 'open' | 'closed';

export type RealtimeSubscription = {
  channel: string;
  key?: string;
  only: string[];
  onEvent?: (event: InvalidateEvent) => void;
};

export type RealtimeManagerOptions = {
  url: string;
  throttleMs: number;
  reload: (only: string[]) => void;
  EventSourceImpl?: typeof EventSource;
  random?: () => number;
  probe?: StreamProbe;
};
