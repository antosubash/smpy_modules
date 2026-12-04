/** Shared TypeScript types for `@simple-module-py/search` API responses and UI props. */

export type SearchMode = 'keyword' | 'hybrid';

export type SearchStatusFilter = '' | 'published' | 'draft';

export type SearchSort = 'relevance' | 'sort_date' | 'title';

export interface SearchSourceInfo {
  id: string;
  label: string;
  label_key: string;
}

export interface SearchHit {
  source_id: string;
  doc_id: string;
  locale: string;
  title: string;
  snippet: string;
  url: string;
  admin_url: string;
  visibility: string;
  is_published: boolean;
  score: number;
  facets: Record<string, unknown>;
  sort_date: string | null;
}

export interface SourceFacet {
  source_id: string;
  label: string;
  label_key: string;
  count: number;
}

export type SourceStatus = SourceFacet;

export interface SearchResponse {
  query: string;
  total: number;
  limit: number;
  offset: number;
  mode: SearchMode;
  hits: SearchHit[];
  facets: SourceFacet[];
}

export interface SearchSuggestion {
  source_id: string;
  doc_id: string;
  title: string;
  url: string;
  locale: string;
}

export interface SearchSuggestResponse {
  query: string;
  suggestions: SearchSuggestion[];
}

export interface IndexStatus {
  total_documents: number;
  public_documents: number;
  embedded_documents: number;
  pending_outbox: number;
  failed_outbox: number;
  indexing_paused: boolean;
  semantic_enabled: boolean;
  sources: SourceStatus[];
}

export interface ReindexResponse {
  status: 'queued' | 'completed';
  sources?: string[];
  indexed?: Record<string, number>;
}

export interface PauseResponse {
  indexing_paused: boolean;
}

export interface AdminSearchParams {
  q?: string;
  source?: string[];
  locale?: string;
  status?: SearchStatusFilter;
  sort?: SearchSort;
  limit?: number;
  offset?: number;
}

export interface PublicSearchParams {
  q?: string;
  source?: string[];
  locale?: string;
  limit?: number;
  offset?: number;
}
