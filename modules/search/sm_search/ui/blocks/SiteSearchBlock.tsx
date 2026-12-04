/** `SiteSearch` Puck block configuration for PageBuilder. */

import type { ComponentConfig } from '@puckeditor/core';
import { localizeFields } from '@simple-module-py/pagebuilder';

import { keys, translate } from '../utils/i18n';
import {
  clampMaxResults,
  type SiteSearchMode,
  type SiteSearchProps,
  SiteSearchRender,
} from './SiteSearchRender';

const copy = keys.search.block;
type Fields = NonNullable<ComponentConfig<SiteSearchProps>['fields']>;

const staticFields = {
  mode: {
    type: 'radio' as const,
    label: copy.mode,
    options: [
      { label: copy.mode_redirect, value: 'redirect' as SiteSearchMode },
      { label: copy.mode_inline, value: 'inline' as SiteSearchMode },
    ],
  },
  placeholder: {
    type: 'text' as const,
    label: copy.placeholder,
  },
  maxResults: {
    type: 'number' as const,
    label: copy.max_results,
    min: 1,
    max: 20,
  },
  showSourceFilter: {
    type: 'radio' as const,
    label: copy.show_source_filter,
    options: [
      { label: copy.yes, value: true },
      { label: copy.no, value: false },
    ],
  },
};

export const SiteSearchBlock: ComponentConfig<SiteSearchProps> = {
  label: copy.label,
  fields: staticFields as unknown as Fields,
  defaultProps: {
    mode: 'redirect',
    placeholder: '',
    maxResults: 5,
    showSourceFilter: false,
  },
  resolveFields: () => localizeFields(staticFields, translate) as unknown as Fields,
  resolveData: ({ props }, { trigger }) =>
    trigger === 'load'
      ? {
          props: {
            ...props,
            mode: props.mode === 'inline' ? 'inline' : 'redirect',
            placeholder:
              typeof props.placeholder === 'string' ? props.placeholder.slice(0, 120) : '',
            maxResults: clampMaxResults(props.maxResults),
            showSourceFilter: Boolean(props.showSourceFilter),
          },
        }
      : { props },
  render: SiteSearchRender,
};
