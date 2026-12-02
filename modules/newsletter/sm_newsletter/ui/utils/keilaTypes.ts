/** Wire types for the Keila integration endpoints under `/api/newsletter`. */

export interface KeilaSettings {
  enabled: boolean;
  base_url: string;
  effective_base_url: string;
  has_api_key: boolean;
  sender_id: string;
}

export interface KeilaSettingsUpdate {
  enabled?: boolean;
  base_url?: string;
  sender_id?: string;
}

export interface KeilaSettingsSaved extends KeilaSettings {
  api_key_cleared: boolean;
}

export interface KeilaSender {
  id: string;
  name: string;
  from_email: string;
  from_name: string | null;
}

export interface KeilaSegment {
  id: string;
  name: string;
  filter: Record<string, unknown> | null;
}

export interface KeilaTestResult {
  ok: boolean;
  senders: KeilaSender[];
  error_code: string | null;
}
