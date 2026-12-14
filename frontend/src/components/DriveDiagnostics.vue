<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import type { RegisterDefinition } from '../api'

type DriveReading = {
  key: string
  tag: string
  description: string
  documented_address: number
  wire_address: number
  function_code: number | null
  count: number
  unit: string
  implementation_status: string
  notes: string
  raw: number | number[] | null
  value: number | Record<string, unknown> | null
  connected: boolean
  read_at_utc: string | null
  error: string | null
}

type DriveDiagnosticsPayload = {
  connected: boolean
  registers: DriveReading[]
  error?: string
}

const props = defineProps<{
  registers: RegisterDefinition[]
  displayNames: Record<string, string>
  timeZone: string
  timeFormat: string
}>()

const readings = ref<Record<string, DriveReading>>({})
const loading = ref(false)
const requestError = ref('')
let requestId = 0

const definitions = computed(() => props.registers
  .filter((register) => register.category === 'undocumented_vfd_status')
  .slice()
  .sort((left, right) => Number(left.documented_address ?? left.address ?? 0) - Number(right.documented_address ?? right.address ?? 0)))

const rows = computed(() => definitions.value.map((definition) => ({
  definition,
  reading: readings.value[definition.key],
})))

const latestReadAt = computed(() => Object.values(readings.value)
  .map((reading) => reading.read_at_utc)
  .filter((value): value is string => Boolean(value))
  .sort()
  .at(-1) || '')

function displayName(register: RegisterDefinition) {
  return props.displayNames[register.key] || register.description || register.key
}

function evidenceLabel(status?: string) {
  if (status === 'confirmed_hmi') return 'HMI correlation recorded'
  if (status === 'provisional_scan') return 'Provisional scan'
  return status || 'Evidence not classified'
}

function formatValue(value: DriveReading['value']) {
  if (typeof value === 'number' && Number.isFinite(value)) {
    return new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value)
  }
  if (value && typeof value === 'object') {
    const label = value.label
    return typeof label === 'string' ? label : JSON.stringify(value)
  }
  return '—'
}

function formatReadTime(value: string | null | undefined) {
  if (!value) return 'No successful read yet'
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return 'Read time unavailable'
  try {
    // Diagnostic register read times follow the dashboard's shared clock preference.
    return new Intl.DateTimeFormat(undefined, {
      dateStyle: 'medium',
      timeStyle: 'medium',
      timeZone: props.timeZone,
      hourCycle: props.timeFormat === '24h' ? 'h23' : 'h12',
    }).format(date)
  } catch {
    return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'medium', hourCycle: props.timeFormat === '24h' ? 'h23' : 'h12' }).format(date)
  }
}

async function refreshReadings() {
  if (loading.value) return
  const thisRequest = ++requestId
  loading.value = true
  requestError.value = ''
  try {
    const payload = await api<DriveDiagnosticsPayload>('/api/drive-diagnostics')
    if (thisRequest !== requestId) return
    const nextReadings = { ...readings.value }
    for (const reading of payload.registers) {
      const previous = nextReadings[reading.key]
      if (reading.raw !== null) {
        nextReadings[reading.key] = reading
      } else if (previous?.raw !== null && previous?.raw !== undefined) {
        // Preserve the last good sample, but label it stale when the new read fails.
        nextReadings[reading.key] = {
          ...reading,
          raw: previous.raw,
          value: previous.value,
          read_at_utc: previous.read_at_utc,
          error: reading.error || 'The latest read failed; showing the last successful value.',
        }
      } else {
        nextReadings[reading.key] = reading
      }
    }
    readings.value = nextReadings
    requestError.value = payload.error || ''
  } catch (error) {
    if (thisRequest === requestId) {
      requestError.value = `Could not read VFD registers: ${String(error)}`
      readings.value = Object.fromEntries(Object.entries(readings.value).map(([key, reading]) => [key, {
        ...reading,
        error: 'The latest read failed; showing the last successful value.',
      }]))
    }
  } finally {
    if (thisRequest === requestId) loading.value = false
  }
}

onMounted(() => { void refreshReadings() })
</script>

<template>
  <section class="drive-diagnostics" aria-label="Drive diagnostics">
    <div class="card drive-intro">
      <div>
        <div class="eyebrow">Read-only verification</div>
        <h2>VSD register readings</h2>
        <p class="muted">These scan-derived values are not documented in the STS register tables and are not part of scheduled collection or history. Readings are requested once when this page opens and only again when refreshed.</p>
      </div>
      <div class="drive-read-controls">
        <span class="pill" role="status" aria-live="polite">{{ loading ? 'Reading drive values' : latestReadAt ? `Last read ${formatReadTime(latestReadAt)}` : 'No values read yet' }}</span>
        <button type="button" :disabled="loading" @click="refreshReadings">{{ loading ? 'Reading…' : 'Read drive values' }}</button>
      </div>
    </div>

    <div v-if="requestError" class="notice" role="alert">{{ requestError }}</div>
    <div v-if="!definitions.length" class="card empty">
      <h2>No VFD diagnostic points are cataloged</h2>
      <p>There are no scan-derived VSD points available for display.</p>
    </div>
    <div v-else class="drive-register-grid">
      <article v-for="row in rows" :key="row.definition.key" class="card drive-register-card">
        <header class="drive-register-heading">
          <div>
            <div class="eyebrow">{{ row.definition.tag || row.definition.key }}</div>
            <h3>{{ displayName(row.definition) }}</h3>
          </div>
          <span class="pill">{{ evidenceLabel(row.definition.implementation_status) }}</span>
        </header>

        <div class="drive-address-grid">
          <div><small>Catalog address</small><strong>{{ row.definition.documented_address ?? row.definition.address ?? '—' }}</strong></div>
          <div><small>Wire address</small><strong>{{ row.definition.wire_address ?? '—' }}</strong></div>
          <div><small>Modbus function</small><strong>{{ row.definition.function_code == null ? 'Not validated' : `${String(row.definition.function_code).padStart(2, '0')} — Read input registers` }}</strong></div>
          <div><small>16-bit words</small><strong>{{ row.definition.width ?? '—' }}</strong></div>
        </div>

        <div class="drive-live-reading" :class="{ 'drive-reading-stale': row.reading?.error }">
          <small>Decoded value</small>
          <strong>{{ formatValue(row.reading?.value ?? null) }}<span v-if="row.reading?.unit"> {{ row.reading.unit }}</span></strong>
          <span class="muted">Raw register: {{ row.reading?.raw == null ? '—' : JSON.stringify(row.reading.raw) }}</span>
          <span class="muted">{{ formatReadTime(row.reading?.read_at_utc) }}</span>
          <p v-if="row.reading?.error" class="drive-read-error" role="status">{{ row.reading.error }}</p>
        </div>

        <details v-if="row.definition.notes" class="drive-evidence">
          <summary>Mapping evidence and notes</summary>
          <p>{{ row.definition.notes }}</p>
        </details>
      </article>
    </div>
  </section>
</template>

<style scoped>
.drive-diagnostics { display: grid; gap: var(--space-3); }
.drive-intro { display: flex; justify-content: space-between; align-items: center; gap: var(--space-4); }
.drive-intro h2 { margin: 4px 0; }
.drive-intro p { max-width: 850px; margin-bottom: 0; }
.drive-read-controls { display: flex; align-items: center; justify-content: flex-end; gap: var(--space-2); flex-wrap: wrap; }
.drive-register-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 330px), 1fr)); gap: var(--space-3); }
.drive-register-card { display: grid; align-content: start; gap: var(--space-3); min-width: 0; }
.drive-register-heading { display: flex; justify-content: space-between; align-items: flex-start; gap: var(--space-2); }
.drive-register-heading h3 { margin: 2px 0 0; font-size: 16px; }
.drive-address-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--space-2); }
.drive-address-grid > div { display: grid; gap: 4px; min-width: 0; padding: 9px; border: 1px solid var(--line); border-radius: 4px; background: var(--raised); }
.drive-address-grid small, .drive-live-reading small { color: var(--muted); }
.drive-address-grid strong { overflow-wrap: anywhere; }
.drive-live-reading { display: grid; gap: 4px; padding: 12px; border: 1px solid var(--border-success-soft); border-radius: 4px; background: var(--surface-success); }
.drive-live-reading > strong { font-size: 24px; font-variant-numeric: tabular-nums; }
.drive-live-reading > strong span { font-size: 14px; font-weight: 600; }
.drive-reading-stale { border-color: var(--border-warning); background: var(--surface-warning-soft); }
.drive-read-error { margin: 4px 0 0; color: var(--amber); overflow-wrap: anywhere; }
.drive-evidence { color: var(--muted); }
.drive-evidence summary { cursor: pointer; color: var(--text); }
.drive-evidence p { margin: 8px 0 0; line-height: 1.45; }
@media (max-width: 900px) {
  .drive-intro { align-items: flex-start; flex-direction: column; }
  .drive-read-controls { justify-content: flex-start; }
}
@media (max-width: 420px) {
  .drive-address-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
