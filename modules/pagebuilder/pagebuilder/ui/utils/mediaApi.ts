/** Media library calls, upload progress, and srcset helpers. */

import { csrfHeaders } from './csrf';
import { keys, translate } from './i18n';
import { BASE, request } from './request';
import type {
  MediaAssetDetail,
  MediaAssetRead,
  MediaListQuery,
  MediaListResponse,
  UploadMediaOptions,
} from './types';
import { UploadError, uploadNetworkError, uploadRejected } from './uploadError';

function buildMediaQuery(params: MediaListQuery | undefined): string {
  if (!params) return '';
  const qs = new URLSearchParams();
  if (params.search !== undefined && params.search !== '') qs.set('search', params.search);
  if (params.content_type) qs.set('content_type', params.content_type);
  // Explicitly preserve `folder=""` — that's how the API expresses the
  // "Unfiled" bucket. URLSearchParams keeps empty values as `key=`.
  if (params.folder !== undefined) qs.set('folder', params.folder);
  if (params.min_size_bytes !== undefined) qs.set('min_size_bytes', String(params.min_size_bytes));
  if (params.max_size_bytes !== undefined) qs.set('max_size_bytes', String(params.max_size_bytes));
  if (params.cursor !== undefined) qs.set('cursor', String(params.cursor));
  if (params.offset !== undefined) qs.set('offset', String(params.offset));
  if (params.limit !== undefined) qs.set('limit', String(params.limit));
  const q = qs.toString();
  return q ? `?${q}` : '';
}

export const listMedia = (params?: MediaListQuery) =>
  request<MediaListResponse>(`/uploads${buildMediaQuery(params)}`);

export const uploadMedia = (
  file: File,
  options: UploadMediaOptions = {},
): Promise<MediaAssetRead> => {
  const { folder, onProgress, signal } = options;
  const body = new FormData();
  body.append('file', file);
  if (folder !== undefined && folder !== null && folder !== '') {
    body.append('folder', folder);
  }
  // XHR (not fetch), so there is an upload-progress event; fetch exposes no
  // progress callback. Every upload takes this one path, with or without
  // `onProgress`, so a rejection reads the same from the media library and
  // from a block's image field: a translated `UploadError`, never the
  // server's English `detail` or the browser's own network-error text.
  return new Promise<MediaAssetRead>((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'));
      return;
    }
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${BASE}/uploads`);
    xhr.withCredentials = true;
    xhr.responseType = 'text';
    for (const [name, value] of Object.entries(csrfHeaders('POST'))) {
      xhr.setRequestHeader(name, value);
    }
    xhr.setRequestHeader('Accept', 'application/json');
    if (onProgress) {
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) onProgress(e.loaded, e.total);
      };
    }
    xhr.onload = () => {
      if (xhr.status < 200 || xhr.status >= 300) {
        reject(uploadRejected(xhr.status, xhr.responseText));
        return;
      }
      try {
        resolve(JSON.parse(xhr.responseText) as MediaAssetRead);
      } catch {
        // A 2xx whose body is not the asset JSON (a proxy's HTML page, say):
        // the status is not the problem, so do not report it as one.
        reject(new UploadError(translate(keys.pagebuilder.bundle.upload_failed)));
      }
    };
    xhr.onerror = () => reject(uploadNetworkError());
    xhr.onabort = () => reject(new DOMException('Aborted', 'AbortError'));
    const abortUpload = () => xhr.abort();
    signal?.addEventListener('abort', abortUpload, { once: true });
    xhr.onloadend = () => signal?.removeEventListener('abort', abortUpload);
    xhr.send(body);
  });
};

export const deleteMedia = (id: number) => request<void>(`/uploads/${id}`, { method: 'DELETE' });

export const DEFAULT_IMAGE_SIZES = '(max-width: 768px) 100vw, 768px';

export function buildSrcset(asset: MediaAssetRead): string {
  return Object.values(asset.variants)
    .slice()
    .sort((a, b) => a.width - b.width)
    .map((v) => `${v.url} ${v.width}w`)
    .join(', ');
}

// Cache of MediaAssetRead objects the media picker has shown, keyed by
// asset URL. The Image block's `resolveData` reads from this so the
// auto-fill round-trip doesn't have to refetch the full list that the
// picker just loaded. Falls back to a fresh `listMedia()` for URLs not
// in the cache (manual entry, page reload, etc.).
const pickedAssetCache = new Map<string, MediaAssetRead>();

export function rememberPickedAsset(asset: MediaAssetRead): void {
  pickedAssetCache.set(asset.url, asset);
}

export async function lookupAsset(url: string): Promise<MediaAssetRead | undefined> {
  const cached = pickedAssetCache.get(url);
  if (cached) return cached;
  const { items } = await listMedia();
  for (const item of items) pickedAssetCache.set(item.url, item);
  return pickedAssetCache.get(url);
}

/** One asset with the pages that reference it. */
export const getAssetDetail = (id: number, signal?: AbortSignal) =>
  request<MediaAssetDetail>(`/uploads/${id}`, { signal });

/** Describe the asset. Alt text edited here changes every page using it. */
export const updateAsset = (
  id: number,
  body: { alt_text?: string; caption?: string; credit?: string },
) => request<MediaAssetDetail>(`/uploads/${id}`, { method: 'PUT', body: JSON.stringify(body) });

/** Delete, but 409 with referencing pages/sibling items while in use unless forced. */
export const deleteAssetIfUnused = (id: number, options?: { force?: boolean }) =>
  request<void>(`/uploads/${id}/checked${options?.force ? '?force=true' : ''}`, {
    method: 'DELETE',
  });

export interface SuggestAltTextResponse {
  alt_text: string;
  locale: string;
  model_name: string;
}

export interface BulkAltTextItem {
  asset_id: number;
  original_filename: string;
  url: string;
  suggested_alt_text: string | null;
  model_name: string | null;
  error: string | null;
}

export interface BulkAltTextJobRead {
  job_id: string;
  status: 'queued' | 'running' | 'succeeded' | 'failed';
  locale: string;
  total: number;
  processed: number;
  suggestions: BulkAltTextItem[];
  error: string | null;
}

/** Suggest alt text for one media asset without saving it. */
export const suggestMediaAltText = (
  id: number,
  body: { locale?: string } = {},
  signal?: AbortSignal,
) =>
  request<SuggestAltTextResponse>(`/uploads/${id}/suggest-alt-text`, {
    method: 'POST',
    body: JSON.stringify(body),
    signal,
  });

/** Start a background bulk alt-text suggestion job for images missing alt text. */
export const startBulkSuggestAltText = (
  body: { locale?: string; folder?: string | null; limit?: number } = {},
  signal?: AbortSignal,
) =>
  request<BulkAltTextJobRead>('/uploads/suggest-alt-text/bulk', {
    method: 'POST',
    body: JSON.stringify(body),
    signal,
  });

/** Fetch status and reviewable suggestions for a bulk alt-text job (realtime updates and fallback polling). */
export const getBulkSuggestAltText = (jobId: string, signal?: AbortSignal) =>
  request<BulkAltTextJobRead>(`/uploads/suggest-alt-text/bulk/${encodeURIComponent(jobId)}`, {
    signal,
  });

export type {
  ExternalMediaUsage,
  MediaAssetDetail,
  MediaInUseConflict,
  MediaUsage,
} from './types';
