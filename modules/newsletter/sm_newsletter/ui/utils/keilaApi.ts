/** Typed client for the Keila endpoints under `/api/newsletter`. */

import { read, send } from './http';
import type {
  KeilaSegment,
  KeilaSender,
  KeilaSettings,
  KeilaSettingsSaved,
  KeilaSettingsUpdate,
  KeilaTestResult,
} from './keilaTypes';

export const keilaApi = {
  getKeilaSettings: (signal?: AbortSignal) => read<KeilaSettings>('/settings/keila', signal),
  updateKeilaSettings: (body: KeilaSettingsUpdate) =>
    send<KeilaSettingsSaved>('/settings/keila', 'PUT', body),
  setKeilaApiKey: (api_key: string) =>
    send<{ has_api_key: boolean }>('/settings/keila-api-key', 'PUT', { api_key }),
  testKeilaConnection: () => send<KeilaTestResult>('/settings/keila/test', 'POST'),
  listKeilaSenders: (signal?: AbortSignal) =>
    read<{ items: KeilaSender[] }>('/keila/senders', signal),
  listKeilaSegments: (signal?: AbortSignal) =>
    read<{ items: KeilaSegment[] }>('/keila/segments', signal),
};

export const {
  getKeilaSettings,
  updateKeilaSettings,
  setKeilaApiKey,
  testKeilaConnection,
  listKeilaSenders,
  listKeilaSegments,
} = keilaApi;
