import { Window } from 'happy-dom';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { vi } from 'vitest';
import { EventSourceImpl, FakeEventSource } from '../realtime/eventSource-test-support';

export function setupHookDom(): Root {
  vi.useFakeTimers();
  const window = new Window();
  vi.stubGlobal('window', window);
  vi.stubGlobal('document', window.document);
  vi.stubGlobal('EventSource', EventSourceImpl);
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  FakeEventSource.instances = [];
  return createRoot(document.createElement('div'));
}

export function teardownHookDom(root: Root): void {
  act(() => root.unmount());
  vi.unstubAllGlobals();
  vi.useRealTimers();
}
