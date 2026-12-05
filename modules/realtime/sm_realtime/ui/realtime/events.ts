export type InvalidateEvent = {
  channel: string;
  key: string | null;
  event: string;
  only: string[];
};

export function readData(event: MessageEvent<string>): Record<string, unknown> | null {
  try {
    const data: unknown = JSON.parse(event.data);
    return data && typeof data === 'object' ? (data as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

export function readInvalidation(event: MessageEvent<string>): InvalidateEvent | null {
  const data = readData(event);
  if (
    !data ||
    typeof data.channel !== 'string' ||
    (data.key !== null && typeof data.key !== 'string') ||
    typeof data.event !== 'string' ||
    !Array.isArray(data.only) ||
    !data.only.every((value) => typeof value === 'string')
  ) {
    return null;
  }
  return { channel: data.channel, key: data.key, event: data.event, only: data.only };
}
