export type Snapshot = {
  connected?: boolean
  time?: string
  values?: Record<string, { value?: unknown; raw?: unknown; unit?: string; decoded?: { label?: string } }>
  counters?: Record<string, { formatted?: string; value?: unknown; raw?: unknown }>
  collector?: { running?: boolean; recording_enabled?: boolean }
  error?: string | null
}

export type RegisterDefinition = {
  key: string
  tag?: string
  description?: string
  address?: number | string
  wire_address?: number | string
  width?: number
  function_code?: number
  category?: string
  metric?: string
  unit?: string
  scale?: number | string
  raw_type?: string
  decoder?: string
  access?: string
  implementation_status?: string
  notes?: string
  value_labels?: Array<{ raw_value: number; label: string; description?: string; model_scope?: string; source_document?: string; source_page?: string; verified?: boolean }>
}

export type Catalog = { registers: RegisterDefinition[]; summary?: Record<string, unknown> }
export type Observation = { captured_at_utc: string; decoded_numeric?: number | null; unit?: string; status?: string }

export async function api<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, options)
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  return response.json() as Promise<T>
}
