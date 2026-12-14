export type Snapshot = {
  connected?: boolean
  time?: string | null
  polls?: {
    process_status?: { connected?: boolean; time?: string | null; error?: string | null }
    counters?: { connected?: boolean; time?: string | null; error?: string | null }
    warnings?: { connected?: boolean; time?: string | null; error?: string | null }
  }
  warnings?: Record<string, { register?: number; raw?: number; decoded?: { active_bits?: number[] } }>
  values?: Record<string, { value?: unknown; raw?: unknown; unit?: string; status?: string; sampled_at_utc?: string; decoded?: { label?: string } }>
  counters?: Record<string, { formatted?: string; value?: unknown; raw?: unknown; status?: string; sampled_at_utc?: string }>
  collector?: { running?: boolean; recording_enabled?: boolean; errors?: Record<string, string>; error_at?: string }
  // Live gate state helps operators understand why routine telemetry is absent.
  ingestion?: { paused?: boolean; reason?: string | null }
  error?: string | null
}

export type RegisterDefinition = {
  key: string
  tag?: string
  description?: string
  documented_address?: number | string
  documented_address_end?: number | string
  address?: number | string
  wire_address?: number | string
  width?: number
  function_code?: number
  function_description?: string | null
  category?: string
  metric?: string
  unit?: string
  scale?: number | string
  minimum?: number | null
  default?: number | null
  maximum?: number | null
  raw_type?: string
  decoder?: string
  access?: string
  implementation_status?: string
  pilot_tracking?: 'process_status' | 'counter' | null
  pilot_dashboard_key?: string | null
  pilot_display_group?: 'context' | 'metric' | 'counter' | null
  pilot_display_label?: string | null
  collection_eligible?: boolean
  collection_settings?: RegisterCollectionSettings
  notes?: string
  value_labels?: Array<{ raw_value: number; label: string; description?: string; model_scope?: string; source_document?: string; source_page?: string; verified?: boolean }>
  bit_labels?: Array<{ bit_index: number; warning_number: number; label: string; model_scope?: string; source_document?: string; source_page?: string; verified?: boolean }>
}

export type RegisterCollectionSettings = {
  enabled: boolean
  use_baseline: boolean
  poll_interval_seconds: number | null
  save_mode: 'timer' | 'change' | 'trigger'
  save_interval_seconds: number | null
  change_threshold: number
  trigger_operator: 'above' | 'below' | 'equals'
  trigger_value: number
}

export type Catalog = { registers: RegisterDefinition[]; summary?: Record<string, unknown> }
export type Observation = {
  captured_at_utc: string
  decoded_numeric?: number | null
  unit?: string
  status?: string
  source?: string
  sample_count?: number
  source_point_count?: number
  bucket_seconds?: number
  gap_reason?: 'offline_poll' | 'sampling_gap' | 'counter_discontinuity'
  counter_event_type?: CounterHistoryEvent['event_type']
  gap_seconds?: number
  minimum_numeric?: number | null
  maximum_numeric?: number | null
  bucket_start_utc?: string
  bucket_end_utc?: string
  source_start_utc?: string
  source_end_utc?: string
  source_resolution_seconds?: number
  contains_rollup?: boolean
  time_semantics?: 'sample' | 'interval_average' | 'last_sample' | 'interval_last_sample'
}
export type HistoryPayload = {
  register_key?: string | null
  observations: Observation[]
  range?: { start_utc: string; end_utc: string }
  point_count?: number
  represented_sample_count?: number
  resolution_seconds?: number | null
  downsampled?: boolean
  expected_interval_seconds?: number
  gap_threshold_seconds?: number
  offline_intervals?: { started_at_utc: string; finished_at_utc: string; poll_group: string }[]
  counter_events?: CounterHistoryEvent[]
  counter_events_truncated?: boolean
  error?: string
}
export type CounterHistoryEvent = {
  id: number
  captured_at_utc: string
  event_type: 'counter_reset' | 'counter_rollover' | 'invalid_read' | 'read_recovered' | 'possible_controller_replacement'
  previous_value: number | null
  current_value: number | null
  delta_value: number | null
  details: Record<string, unknown>
  register_key: string
  description: string
  unit: string | null
}
export type DiscreteHistoryEvent = {
  id: number
  captured_at_utc: string
  event_type: 'initial' | 'value_change' | 'quality_change'
  decoder: string
  previous_value: Record<string, unknown> | null
  new_value: Record<string, unknown> | null
  previous_status: string | null
  previous_error_code: string | null
  status: string
  error_code: string | null
  error_text: string | null
  register_key: string
  tag: string
  description: string
  catalog_version: string
}
export type DiscreteHistoryPayload = {
  events: DiscreteHistoryEvent[]
  range?: { start_utc: string; end_utc: string }
  event_count?: number
  truncated?: boolean
  limit?: number
  error?: string
}
export type DeliveryStatus = {
  enabled?: boolean
  configured?: boolean
  state?: string
  url?: string
  http_method?: string
  auth_mode?: string
  credentials_configured?: boolean
  api_key_header?: string | null
  timeout_seconds?: number
  interval_seconds?: number
  batch_size?: number
  verify_tls?: boolean
  payload_schema?: string
  configuration_source?: string
  worker_running?: boolean
  last_success_at_utc?: string | null
  last_error?: string | null
  backlog_state?: 'normal' | 'growing' | 'warning' | 'recovering'
  backlog_warning_threshold?: number
  backlog_recovery_threshold?: number
  queue?: { total?: number; pending?: number; failed?: number; sent?: number; acknowledged?: number }
}

export type SoftwareCommitVersion = {
  commit: string
  title: string
  date: string
  installed_at?: string | null
}

export type SoftwareUpdateStatus = {
  supported?: boolean
  state?: 'idle' | 'checking' | 'available' | 'updating' | 'up_to_date' | 'restarting' | 'complete' | 'error'
  stage?: string
  message?: string
  detail?: string
  commit?: string
  reason?: string
  last_checked_at?: string | null
  auto_install_enabled?: boolean
  check_interval_minutes?: number
  installed_version?: SoftwareCommitVersion | null
  available_version?: SoftwareCommitVersion | null
  working_tree_dirty?: boolean
}

export async function api<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, options)
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  return response.json() as Promise<T>
}
