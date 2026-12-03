/** Page, layout, and revision calls against the pagebuilder admin API. */

import { request } from './request';
import type {
  LayoutDetail,
  LayoutRevisionRead,
  LayoutUpdate,
  LocalesResponse,
  PageDetail,
  PageRead,
  PageRevisionRead,
  PageTranslationPayload,
  PageWritePayload,
  RevisionDiff,
  ScheduleRequest,
} from './types';

export const createPage = (
  data: PageWritePayload & { title: string; slug: string; locale?: string },
) => request<PageDetail>('/pages', { method: 'POST', body: JSON.stringify(data) });

/** Pages waiting out the retention window. */
export const listTrash = () => request<{ items: PageRead[] }>('/pages/trash');

/** Bring a trashed page back. It returns as a draft, never straight to live. */
export const restorePage = (id: number) =>
  request<PageDetail>(`/pages/${id}/restore`, { method: 'POST' });

/** Remove a trashed page for good. Not reversible. */
export const purgePage = (id: number) => request<void>(`/pages/${id}/purge`, { method: 'DELETE' });

/** Pages offered as starting points by the New page dialog. */
export const listTemplates = (signal?: AbortSignal) =>
  request<{ items: PageRead[] }>('/pages/templates', { signal });

/** Every page, for the "copy a page" and parent selects.
 *
 * `locale` narrows to one language — what the parent select wants, since
 * breadcrumbs must not cross languages. */
export const listPages = (signal?: AbortSignal, locale?: string) =>
  request<{ items: PageRead[] }>(
    locale ? `/pages?locale=${encodeURIComponent(locale)}` : '/pages',
    {
      signal,
    },
  );

/** One page with its translation group — what the language controls read. */
export const getPage = (id: number, signal?: AbortSignal) =>
  request<PageDetail>(`/pages/${id}`, { signal });

/** Which languages a page may be authored in. */
export const listLocales = (signal?: AbortSignal) =>
  request<LocalesResponse>('/locales', { signal });

/** Start this page's counterpart in another language. Returns the new page. */
export const createTranslation = (id: number, body: PageTranslationPayload) =>
  request<PageDetail>(`/pages/${id}/translations`, {
    method: 'POST',
    body: JSON.stringify(body),
  });

export const savePage = (id: number, data: PageWritePayload) =>
  request<PageDetail>(`/pages/${id}`, { method: 'PUT', body: JSON.stringify(data) });

export const deletePage = (id: number) => request<void>(`/pages/${id}`, { method: 'DELETE' });

function noteBody(note?: string | null, expected_updated_at?: string | null): BodyInit {
  return JSON.stringify({
    ...(note ? { note } : {}),
    ...(expected_updated_at === undefined ? {} : { expected_updated_at }),
  });
}

export const publishPage = (id: number, note?: string | null, token?: string | null) =>
  request<PageRead>(`/pages/${id}/publish`, {
    method: 'POST',
    body: noteBody(note, token),
  });

export const unpublishPage = (id: number, note?: string | null, token?: string | null) =>
  request<PageRead>(`/pages/${id}/unpublish`, {
    method: 'POST',
    body: noteBody(note, token),
  });

export const submitPage = (id: number, note?: string | null, token?: string | null) =>
  request<PageRead>(`/pages/${id}/submit`, {
    method: 'POST',
    body: noteBody(note, token),
  });

export const approvePage = (id: number, note?: string | null, token?: string | null) =>
  request<PageRead>(`/pages/${id}/approve`, {
    method: 'POST',
    body: noteBody(note, token),
  });

export const rejectPage = (id: number, note: string, token?: string | null) =>
  request<PageRead>(`/pages/${id}/reject`, {
    method: 'POST',
    body: noteBody(note, token),
  });

export const listPendingPages = () => request<{ items: PageRead[] }>('/pages/pending');

export const schedulePage = (id: number, body: ScheduleRequest) =>
  request<PageRead>(`/pages/${id}/schedule`, {
    method: 'POST',
    body: JSON.stringify(body),
  });

export const listRevisions = (id: number) =>
  request<{ items: PageRevisionRead[] }>(`/pages/${id}/revisions`);

export const restoreRevision = (pageId: number, revisionId: number, token?: string | null) =>
  request<PageDetail>(`/pages/${pageId}/revisions/${revisionId}/restore`, {
    method: 'POST',
    body: noteBody(null, token),
  });

export const diffRevisions = (pageId: number, beforeId: number, afterId: number) =>
  request<RevisionDiff>(`/pages/${pageId}/revisions/${beforeId}/diff/${afterId}`);

export const getLayout = () => request<LayoutDetail>('/layout');

export const saveLayout = (body: LayoutUpdate) =>
  request<LayoutDetail>('/layout', {
    method: 'PUT',
    body: JSON.stringify(body),
  });

export const listLayoutRevisions = () =>
  request<{ items: LayoutRevisionRead[] }>('/layout/revisions');

export const restoreLayoutRevision = (revisionId: number, token?: string | null) =>
  request<LayoutDetail>(`/layout/revisions/${revisionId}/restore`, {
    method: 'POST',
    body: noteBody(null, token),
  });

export type SeoSuggestField = 'meta_title' | 'meta_description';

export interface SeoSuggestRequest {
  field: SeoSuggestField;
  page_id?: number | null;
  title?: string | null;
  locale?: string | null;
  draft_data?: Record<string, unknown> | null;
}

export interface SeoSuggestResponse {
  suggestion: string;
  field: SeoSuggestField;
  locale: string;
  model: string;
}

export const suggestPageSeo = (body: SeoSuggestRequest, signal?: AbortSignal) =>
  request<SeoSuggestResponse>('/pages/suggest-seo', {
    method: 'POST',
    body: JSON.stringify(body),
    signal,
  });
