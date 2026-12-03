/** Puck's `Data` <-> the stored body (a list of blocks, no `root`, ruling R8). */

import type { Data } from '@puckeditor/core';

import type { Block } from './types';

export const EMPTY_PUCK_DATA: Data = { root: { props: {} }, content: [] };

export function toPuckData(body: Block[]): Data {
  return {
    root: { props: {} },
    content: body.map((block) => ({ type: block.type, props: { ...block.props } })),
  };
}

export function fromPuckData(data: Data): Block[] {
  return data.content.map((item) => ({
    type: item.type as Block['type'],
    props: { ...item.props } as Block['props'],
  }));
}

export function replaceBlockInPuckData(
  data: Data,
  blockId: string,
  fresh: Block | undefined,
): Data {
  return {
    ...data,
    content: data.content.map((item) =>
      fresh && item.props.id === blockId ? { type: fresh.type, props: { ...fresh.props } } : item,
    ),
  };
}
