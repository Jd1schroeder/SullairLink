<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '../api'
import type { RegisterDefinition } from '../api'

type SequenceReading = {
  key: string
  raw: number | number[] | null
  value: number | Record<string, unknown> | null
  unit: string
  connected: boolean
  read_at_utc: string | null
  error: string | null
}

type SequenceDiagnosticsPayload = {
  connected: boolean
  registers: SequenceReading[]
  error?: string
}

type MachineSlot = {
  index: number
  points: RegisterDefinition[]
}

const props = defineProps<{
  registers: RegisterDefinition[]
  displayNames: Record<string, string>
  timeZone: string
  timeFormat: string
}>()

const readings = ref<Record<string, SequenceReading>>({})
const loading = ref(false)
const requestError = ref('')
let requestId = 0

const sequenceDefinitions = computed(() => props.registers.filter((register) => register.category === 'sequencing'))
const settingDefinitions = computed(() => props.registers
  .filter((register) => register.category === 'sequencing_settings')
  .slice()
  .sort((left, right) => Number(left.documented_address ?? left.address ?? 0) - Number(right.documented_address ?? right.address ?? 0)))
const definitionsByKey = computed(() => new Map(props.registers.map((register) => [register.key, register])))

function definition(key: string) {
  return definitionsByKey.value.get(key)
}

const supervisorPoints = computed(() => [
  'superseq_state',
  'sequence_next_to_load',
  'sequence_next_to_start',
  'sequence_next_to_unload',
  'sequence_number_running',
  'sequence_number_loaded',
  'sequence_system_pressure',
].map(definition).filter((point): point is RegisterDefinition => Boolean(point)))

const indexZeroPoints = computed(() => [
  'sequence_hours_00', 'sequence_mode_00', 'sequence_status_00',
].map(definition).filter((point): point is RegisterDefinition => Boolean(point)))

const machineSlots = computed<MachineSlot[]>(() => Array.from({ length: 16 }, (_, offset) => {
  const index = offset + 1
  const suffix = String(index).padStart(2, '0')
  return {
    index,
    points: [
      definition(`sequence_capacity_${suffix}`),
      definition(`sequence_hours_${suffix}`),
      definition(`sequence_mode_${suffix}`),
      definition(`sequence_pressure_${suffix}`),
      definition(`sequence_status_${suffix}`),
    ].filter((point): point is RegisterDefinition => Boolean(point)),
  }
}))

const latestReadAt = computed(() => Object.values(readings.value)
  .map((reading) => reading.read_at_utc)
  .filter((value): value is string => Boolean(value))
  .sort()
  .at(-1) || '')

function displayName(register: RegisterDefinition) {
  return props.displayNames[register.key] || register.description || register.key
}

function formatValue(value: SequenceReading['value']) {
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
    // Sequence register read times follow the dashboard's shared clock preference.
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

function rawValue(register: RegisterDefinition) {
  const value = readings.value[register.key]?.raw
  return value == null ? '—' : JSON.stringify(value)
}

function catalogAddress(register: RegisterDefinition) {
  const start = register.documented_address ?? register.address ?? '—'
  const end = register.documented_address_end
  return end != null && end !== start ? `${start}-${end}` : String(start)
}

function statusLabel(status?: string) {
  if (status === 'poc_extended') return 'Extended catalog point'
  if (status === 'documented_not_implemented') return 'Documented, not tracked'
  if (status === 'catalog_only') return 'Settings reference'
  return status || 'Catalog status unavailable'
}

function retainPreviousReading(reading: SequenceReading, previous?: SequenceReading) {
  if (reading.raw !== null) return reading
  if (previous?.raw !== null && previous?.raw !== undefined) {
    // Retain the last good value after a failed refresh and visibly mark it stale.
    return {
      ...reading,
      raw: previous.raw,
      value: previous.value,
      read_at_utc: previous.read_at_utc,
      error: reading.error || 'The latest read failed; showing the last successful value.',
    }
  }
  return reading
}

async function refreshReadings() {
  if (loading.value) return
  const thisRequest = ++requestId
  loading.value = true
  requestError.value = ''
  try {
    const payload = await api<SequenceDiagnosticsPayload>('/api/sequence-diagnostics')
    if (thisRequest !== requestId) return
    const nextReadings = { ...readings.value }
    for (const reading of payload.registers) {
      nextReadings[reading.key] = retainPreviousReading(reading, nextReadings[reading.key])
    }
    readings.value = nextReadings
    requestError.value = payload.error || ''
  } catch (error) {
    if (thisRequest === requestId) {
      requestError.value = `Could not read sequence registers: ${String(error)}`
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
onBeforeUnmount(() => { requestId += 1 })
</script>

<template>
  <section class="sequence-diagnostics" aria-label="Sequence diagnostics">
    <div class="card sequence-intro">
      <div>
        <div class="eyebrow">Read-only sequence inspection</div>
        <h2>Sequence data and addresses</h2>
        <p class="muted">{{ sequenceDefinitions.length }} status values and {{ settingDefinitions.length }} settings retain the controller's exact index labels. Values are read on page entry and on request only; they are not added to routine collection or history. FC 04 status and FC 03 holding-register settings are displayed read-only.</p>
        <p class="muted">The manual lists some index 00 values without explaining their relationship to machines 01-16. Index 00 is shown separately and is not reassigned to a machine.</p>
        <p class="muted">Register addresses use the catalog's one-based numbering; wire addresses are the zero-based values sent in Modbus requests.</p>
      </div>
      <div class="sequence-controls">
        <span class="pill" role="status" aria-live="polite">{{ loading ? 'Reading sequence registers' : latestReadAt ? `Last read ${formatReadTime(latestReadAt)}` : 'No values read yet' }}</span>
        <button type="button" :disabled="loading" @click="refreshReadings">{{ loading ? 'Reading…' : 'Read sequence values' }}</button>
      </div>
    </div>

    <div v-if="requestError" class="notice" role="alert">{{ requestError }}</div>

    <section class="sequence-section" aria-labelledby="sequence-supervisor-heading">
      <div class="section-head"><div><h2 id="sequence-supervisor-heading">Supervisor values</h2><p class="muted">Controller-level sequencing state and coordination readings.</p></div></div>
      <div class="sequence-point-grid supervisor-grid">
        <article v-for="point in supervisorPoints" :key="point.key" class="card sequence-point">
          <header><div class="eyebrow">{{ point.tag || point.key }}</div><span class="pill">{{ statusLabel(point.implementation_status) }}</span></header>
          <h3>{{ displayName(point) }}</h3>
          <div class="sequence-value" :class="{ 'sequence-value-stale': readings[point.key]?.error }">
            <strong>{{ formatValue(readings[point.key]?.value ?? null) }}<span v-if="readings[point.key]?.unit"> {{ readings[point.key]?.unit }}</span></strong>
            <small>Raw: {{ rawValue(point) }} · Read: {{ formatReadTime(readings[point.key]?.read_at_utc) }}</small>
            <small>Register {{ catalogAddress(point) }} · Wire {{ point.wire_address ?? '—' }} · FC {{ point.function_code == null ? 'not validated' : String(point.function_code).padStart(2, '0') }}</small>
            <small v-if="readings[point.key]?.error" class="sequence-read-error" role="status">{{ readings[point.key]?.error }}</small>
          </div>
          <details v-if="point.notes"><summary>Mapping note</summary><p>{{ point.notes }}</p></details>
        </article>
      </div>
    </section>

    <section v-if="indexZeroPoints.length" class="sequence-section" aria-labelledby="sequence-index-zero-heading">
      <div class="section-head"><div><h2 id="sequence-index-zero-heading">Index 00 values</h2><p class="muted">These entries are present in the manual; their association with machine 01-16 is not specified here.</p></div></div>
      <div class="sequence-point-grid index-zero-grid">
        <article v-for="point in indexZeroPoints" :key="point.key" class="card sequence-point">
          <header><div class="eyebrow">{{ point.tag || point.key }}</div><span class="pill">{{ statusLabel(point.implementation_status) }}</span></header>
          <h3>{{ displayName(point) }}</h3>
          <div class="sequence-value" :class="{ 'sequence-value-stale': readings[point.key]?.error }">
            <strong>{{ formatValue(readings[point.key]?.value ?? null) }}<span v-if="readings[point.key]?.unit"> {{ readings[point.key]?.unit }}</span></strong>
            <small>Raw: {{ rawValue(point) }} · Read: {{ formatReadTime(readings[point.key]?.read_at_utc) }}</small>
            <small>Register {{ catalogAddress(point) }} · Wire {{ point.wire_address ?? '—' }} · FC {{ point.function_code == null ? 'not validated' : String(point.function_code).padStart(2, '0') }}</small>
            <small v-if="readings[point.key]?.error" class="sequence-read-error" role="status">{{ readings[point.key]?.error }}</small>
          </div>
          <details v-if="point.notes"><summary>Mapping note</summary><p>{{ point.notes }}</p></details>
        </article>
      </div>
    </section>

    <section class="sequence-section" aria-labelledby="sequence-machines-heading">
      <div class="section-head"><div><h2 id="sequence-machines-heading">Machine-indexed values</h2><p class="muted">Each card keeps the manual's 01-16 index and shows the address for every value.</p></div></div>
      <div class="sequence-machine-grid">
        <article v-for="slot in machineSlots" :key="slot.index" class="card sequence-machine-card">
          <h3>Index {{ String(slot.index).padStart(2, '0') }}</h3>
          <div class="sequence-machine-points">
            <div v-for="point in slot.points" :key="point.key" class="sequence-machine-point" :class="{ 'sequence-value-stale': readings[point.key]?.error }">
              <div><strong>{{ displayName(point) }}</strong><span>{{ formatValue(readings[point.key]?.value ?? null) }}<template v-if="readings[point.key]?.unit"> {{ readings[point.key]?.unit }}</template></span></div>
              <small>{{ point.tag }} · Reg {{ catalogAddress(point) }} / wire {{ point.wire_address ?? '—' }}</small>
              <small>Raw {{ rawValue(point) }} · FC {{ point.function_code == null ? 'not validated' : String(point.function_code).padStart(2, '0') }}</small>
              <small v-if="point.key.startsWith('sequence_pressure_')" class="sequence-scale-note">Catalog scale x0.0625 PSIG is not independently confirmed for this sequence field; use the raw value for verification.</small>
              <small v-if="readings[point.key]?.error" class="sequence-read-error" role="status">{{ readings[point.key]?.error }}</small>
              <details v-if="point.notes"><summary>Mapping note</summary><p>{{ point.notes }}</p></details>
            </div>
          </div>
        </article>
      </div>
    </section>

    <section class="sequence-section" aria-labelledby="sequence-settings-heading">
      <div class="section-head"><div><h2 id="sequence-settings-heading">Sequence settings</h2><p class="muted">These settings are documented as read/write by Sullair, but this page only reads them. No controller write actions are available.</p></div></div>
      <div class="sequence-point-grid settings-grid">
        <article v-for="point in settingDefinitions" :key="point.key" class="card sequence-point">
          <header><div class="eyebrow">{{ point.tag || point.key }}</div><span class="pill">{{ statusLabel(point.implementation_status) }}</span></header>
          <h3>{{ displayName(point) }}</h3>
          <div class="sequence-value" :class="{ 'sequence-value-stale': readings[point.key]?.error }">
            <strong>{{ formatValue(readings[point.key]?.value ?? null) }}<span v-if="readings[point.key]?.unit"> {{ readings[point.key]?.unit }}</span></strong>
            <small>Raw: {{ rawValue(point) }} · Read: {{ formatReadTime(readings[point.key]?.read_at_utc) }}</small>
            <small>Register {{ catalogAddress(point) }} · Wire {{ point.wire_address ?? '—' }} · FC {{ point.function_code == null ? 'not validated' : String(point.function_code).padStart(2, '0') }} · {{ point.width ?? 1 }} word(s)</small>
            <small v-if="point.minimum != null || point.default != null || point.maximum != null">Raw limits: min {{ point.minimum ?? '—' }}, default {{ point.default ?? '—' }}, max {{ point.maximum ?? '—' }}</small>
            <small v-if="readings[point.key]?.error" class="sequence-read-error" role="status">{{ readings[point.key]?.error }}</small>
          </div>
          <details v-if="point.notes"><summary>Mapping note</summary><p>{{ point.notes }}</p></details>
        </article>
      </div>
    </section>
  </section>
</template>

<style scoped>
.sequence-diagnostics { display: grid; gap: var(--space-4); }
.sequence-intro { display: flex; justify-content: space-between; align-items: center; gap: var(--space-4); }
.sequence-intro h2 { margin: 4px 0; }
.sequence-intro p { max-width: 900px; margin: 5px 0 0; }
.sequence-controls { display: flex; align-items: center; justify-content: flex-end; gap: var(--space-2); flex-wrap: wrap; }
.sequence-section { display: grid; gap: var(--space-2); }
.sequence-section > .section-head { margin: 0; }
.sequence-section > .section-head h2 { margin: 0; }
.sequence-point-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr)); gap: var(--space-3); }
.supervisor-grid { grid-template-columns: repeat(auto-fit, minmax(min(100%, 270px), 1fr)); }
.index-zero-grid { grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr)); }
.sequence-point { display: grid; align-content: start; gap: var(--space-2); min-width: 0; }
.sequence-point header { display: flex; align-items: flex-start; justify-content: space-between; flex-wrap: wrap; gap: var(--space-2); min-width: 0; }
.sequence-point header .eyebrow { min-width: 0; overflow-wrap: anywhere; }
.sequence-point header .pill { max-width: 100%; white-space: normal; overflow-wrap: anywhere; line-height: 1.35; }
.sequence-point h3, .sequence-machine-card h3 { margin: 0; font-size: 16px; }
.sequence-value { display: grid; gap: 4px; width: 100%; max-width: 100%; padding: 10px; border: 1px solid var(--line); border-radius: 4px; background: var(--raised); min-width: 0; }
.sequence-value > strong { font-size: 22px; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.sequence-value > strong span { font-size: 14px; }
.sequence-value small, .sequence-machine-point small { color: var(--muted); overflow-wrap: anywhere; }
.sequence-value-stale { border-color: var(--border-warning) !important; background: var(--surface-warning-soft) !important; }
.sequence-read-error { color: var(--amber) !important; }
.sequence-scale-note { color: var(--amber) !important; }
.sequence-point details, .sequence-machine-point details { color: var(--muted); }
.sequence-point details summary, .sequence-machine-point details summary { cursor: pointer; color: var(--text); }
.sequence-point details p, .sequence-machine-point details p { margin: 6px 0 0; line-height: 1.45; }
.sequence-machine-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 330px), 1fr)); gap: var(--space-3); }
.sequence-machine-card { display: grid; align-content: start; gap: var(--space-2); min-width: 0; }
.sequence-machine-points { display: grid; gap: 8px; }
.sequence-machine-point { display: grid; gap: 3px; min-width: 0; padding: 8px; border: 1px solid var(--border-subtle); border-radius: 4px; background: var(--panel); }
.sequence-machine-point > div { display: flex; justify-content: space-between; gap: 8px; align-items: baseline; }
.sequence-machine-point > div strong { font-size: 13px; }
.sequence-machine-point > div span { font-weight: 700; font-variant-numeric: tabular-nums; text-align: right; }
@media (max-width: 900px) {
  .sequence-intro { align-items: flex-start; flex-direction: column; }
  .sequence-controls { justify-content: flex-start; }
}
</style>
