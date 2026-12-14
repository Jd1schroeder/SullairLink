<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref } from 'vue'
import { CircleAlert, TriangleAlert, X } from '@lucide/vue'
import { api, type Catalog, type CounterHistoryEvent, type DeliveryStatus, type DiscreteHistoryEvent, type DiscreteHistoryPayload, type HistoryPayload, type Observation, type RegisterCollectionSettings, type RegisterDefinition, type Snapshot } from './api'
import logoUrl from './assets/sullairlink_logo.png'
import DeliverySettings from './components/DeliverySettings.vue'
import DriveDiagnostics from './components/DriveDiagnostics.vue'
import RegisterExplorer from './components/RegisterExplorer.vue'
import SequenceDiagnostics from './components/SequenceDiagnostics.vue'
import { useSoftwareUpdates } from './composables/useSoftwareUpdates'

const TrendChart = defineAsyncComponent(() => import('./components/TrendChart.vue'))

type View = 'overview' | 'alarms' | 'trends' | 'events' | 'sequence' | 'drive' | 'registers' | 'settings'
// Settings sections remain independently navigable, including the adjustable ingestion gate.
type SettingsSection = 'equipment' | 'collection' | 'ingestion' | 'display' | 'alarms' | 'delivery' | 'updates'
type ControllerClockPayload = {
  connected?: boolean
  controller_time?: string | null
  captured_at_utc?: string | null
  error?: string
}
const primaryViews: View[] = ['overview', 'alarms', 'trends', 'events']
const diagnosticViews: View[] = ['sequence', 'drive', 'registers']
const views: View[] = [...primaryViews, ...diagnosticViews, 'settings']
const settingsSections: { key: SettingsSection; label: string }[] = [
  { key: 'equipment', label: 'Equipment' },
  { key: 'collection', label: 'Data collection' },
  // Keep availability policy beside collection controls so operators can find it quickly.
  { key: 'ingestion', label: 'Ingestion pause' },
  { key: 'display', label: 'Display' },
  { key: 'alarms', label: 'Alarms' },
  { key: 'delivery', label: 'Data export' },
  { key: 'updates', label: 'Software update' },
]
const initialHash = location.hash.slice(1)
const view = ref<View>(initialHash === 'delivery' || initialHash === 'updates' || initialHash === 'identity' || initialHash === 'ingestion' ? 'settings' : views.includes(initialHash as View) ? initialHash as View : 'overview')
const snapshot = ref<Snapshot>({})
const catalog = ref<Catalog>({ registers: [] })
const delivery = ref<DeliveryStatus>({})
const history = ref<Observation[]>([])
const historyCounts = ref<Record<string, number>>({})
const historyError = ref('')
const historyLoading = ref(false)
const historyRange = ref<{ start_utc: string; end_utc: string } | null>(null)
const historyResolutionSeconds = ref<number | null>(null)
const historyRepresentedSamples = ref(0)
const historyDownsampled = ref(false)
const historyGapThresholdSeconds = ref<number | null>(null)
const counterHistoryEvents = ref<CounterHistoryEvent[]>([])
const counterHistoryEventsTruncated = ref(false)
// Discrete transitions load only on the Events page so they cannot hold up numeric charts.
const discreteHistory = ref<DiscreteHistoryEvent[]>([])
const discreteHistoryError = ref('')
const discreteHistoryTruncated = ref(false)
const discreteHistoryLoading = ref(false)
const discreteHistoryRange = ref<{ start_utc: string; end_utc: string } | null>(null)
const selected = ref<RegisterDefinition | null>(null)
const registerCollectionPolicy = ref<RegisterCollectionSettings | null>(null)
const registerCollectionSaving = ref(false)
const registerCollectionMessage = ref('')
const livePreview = ref<Record<string, any> | null>(null)
const loading = ref(false)
const previewLoading = ref(false)
const dataError = ref('')
const liveReadError = ref('')
// Seed the editor so the page remains renderable before the persisted settings request completes.
const settings = ref<Record<string, any>>({
  collection: {},
  ingestion_pause: {
    enabled: true, conditions: [
      { register_key: 'network_pressure', operator: 'invalid', value: null },
      { register_key: 'network_pressure', operator: 'above', value: 175 },
    ], combine: 'any', pause_on_controller_unreachable: true,
    pause_after_samples: 1, resume_after_samples: 2,
  },
  ingestion_pause_registers: [], connection: {}, database: {}, limits: {},
})
const settingsLoading = ref(false)
const settingsMessage = ref('')
const settingsSection = ref<SettingsSection>(initialHash === 'delivery' ? 'delivery' : initialHash === 'updates' ? 'updates' : initialHash === 'ingestion' ? 'ingestion' : 'equipment')
const identityForm = ref({ name: '', model: '', serial_number: '' })
// Keep the display clock preference with the other browser-local display settings.
const displaySettings = ref({ unitSystem: 'imperial', temperatureUnit: 'F', timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone, timeFormat: '12h', precision: 2, staleSeconds: 15, startupView: 'overview' })
const alarmSettings = ref({ communicationDelaySeconds: 10, bannerEnabled: true })
const discreteCollectionDecoders = new Set([
  'bitfield', 'mode_code', 'language', 'pressure_units', 'temperature_units',
  'mode_set', 'state_code', 'sts_state_code', 'fault_code', 'packed_ymd',
])
// Keep the older dashboard aliases as fallbacks while register-key display names are adopted.
const defaultOperatorLabels: Record<string, string> = {
  discharge: 'Package pressure', sump: 'Sump pressure', oil: 'Oil pressure', network: 'Network pressure',
  temperature: 'Discharge temperature', power: 'Package power', current: 'Package current',
  delivery: 'Delivery percentage', airflow: 'Air delivery', state: 'Operating state', mode: 'Operating mode',
}
const operatorLabels = ref<Record<string, string>>({ ...defaultOperatorLabels })
const displayNameInput = ref('')
const displayNameEditing = ref(false)
const displayNameSaving = ref(false)
const displayNameMessage = ref('')
const controllerClock = ref<ControllerClockPayload | null>(null)
const controllerClockLoading = ref(false)
const controllerClockError = ref('')
let liveTimer: number | undefined
let controllerClockTimer: number | undefined
let liveRequestActive = false
const LIVE_REFRESH_MS = 5000
const CONTROLLER_CLOCK_REFRESH_MS = 60_000
const liveClock = ref(Date.now())
let metadataLoaded = false
let refreshActive = false
// Only the newest trend selection may update the page; older network responses can finish later.
let historyRequestId = 0
// Event-range requests have their own guard because that page loads independently of Trends.
let discreteHistoryRequestId = 0

const pageInfo: Record<View, [string, string]> = {
  overview: ['Overview', 'Live operating condition and recent activity'],
  alarms: ['Alarm summary', 'Active abnormal conditions and communication status'],
  trends: ['Trends', 'Recorded numeric history for selected metrics'],
  events: ['Events', 'Recorded structured-register transitions'],
  sequence: ['Sequence diagnostics', 'Read-only sequence values and address verification'],
  drive: ['Drive diagnostics', 'Read-only VFD values and register verification'],
  registers: ['Register explorer', 'Catalog reference and pilot tracking scope'],
  settings: ['Settings', 'Equipment, data collection, display, alarms, data export, and software updates'],
}
const systemTimeZone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
const fallbackTimeZones = [
  'Africa/Cairo', 'Africa/Johannesburg', 'America/Anchorage', 'America/Chicago', 'America/Denver',
  'America/Los_Angeles', 'America/New_York', 'America/Phoenix', 'America/Toronto', 'America/Vancouver',
  'Asia/Dubai', 'Asia/Hong_Kong', 'Asia/Kolkata', 'Asia/Seoul', 'Asia/Shanghai', 'Asia/Singapore',
  'Australia/Brisbane', 'Australia/Melbourne', 'Australia/Perth', 'Australia/Sydney', 'Europe/Amsterdam',
  'Europe/Berlin', 'Europe/London', 'Europe/Paris', 'Pacific/Auckland', 'UTC',
]
const timeZoneIds = ref([...new Set([
  'UTC', systemTimeZone,
  ...(typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : fallbackTimeZones),
])].sort((left, right) => left.localeCompare(right)))
const timeZoneGroups = computed(() => {
  const regions = [...new Set(timeZoneIds.value.filter((zone) => zone !== 'UTC').map((zone) => zone.split('/')[0]))].sort()
  return [
    { region: 'UTC', zones: ['UTC'] },
    ...regions.map((region) => ({ region, zones: timeZoneIds.value.filter((zone) => zone.startsWith(`${region}/`)) })),
  ]
})
const title = computed(() => pageInfo[view.value][0])
const subtitle = computed(() => pageInfo[view.value][1])
const updatePageVisible = computed(() => view.value === 'settings' && settingsSection.value === 'updates')
const {
  updateStatus, updateBusy, updateReloading, autoInstallSaving, updatePreferenceMessage,
  checkIntervalInput, checkIntervalDirty, checkIntervalSaving,
  loadUpdateStatus, saveCheckInterval, checkForUpdates, installSoftwareUpdate,
  handleAutoInstallChange,
} = useSoftwareUpdates(updatePageVisible)
const processPollTime = computed(() => snapshot.value.polls?.process_status?.time ?? snapshot.value.time ?? null)
const controllerClockParts = computed(() => {
  const value = controllerClock.value?.controller_time
  if (!value) return { time: '—', date: 'No valid clock reading' }
  const [date = '', time = ''] = value.split(' ')
  const [hourText = '', minute = ''] = time.split(':')
  const hour = Number(hourText)
  // Controller time is a local wall clock with no timezone metadata, so format it without converting zones.
  const formattedTime = displaySettings.value.timeFormat === '24h'
    ? time.slice(0, 5)
    : Number.isInteger(hour) && hour >= 0 && hour <= 23
      ? `${String(hour % 12 || 12).padStart(2, '0')}:${minute} ${hour >= 12 ? 'PM' : 'AM'}`
      : time.slice(0, 5)
  return { time: formattedTime || '—', date: date || 'Date unavailable' }
})
const controllerClockAgeSeconds = computed(() => {
  const capturedAt = controllerClock.value?.captured_at_utc
  if (!capturedAt) return null
  const capturedAtMs = new Date(capturedAt).getTime()
  return Number.isFinite(capturedAtMs) ? Math.max(0, Math.floor((liveClock.value - capturedAtMs) / 1000)) : null
})
const controllerClockFreshness = computed(() => {
  if (controllerClockAgeSeconds.value === null) return controllerClockError.value ? 'Clock unavailable' : 'Waiting for first read'
  const age = formatDuration(controllerClockAgeSeconds.value)
  if (controllerClockError.value) {
    return controllerClock.value?.connected
      ? `Clock fields invalid · read ${age} ago`
      : `Update failed · last read ${age} ago`
  }
  if (controllerClockAgeSeconds.value > 90) return `Clock read stale · ${age} old`
  return `Updated ${age} ago`
})
const sampleAgeSeconds = computed(() => {
  const sampledAt = processPollTime.value ? new Date(processPollTime.value).getTime() : NaN
  return Number.isFinite(sampledAt) ? Math.max(0, Math.floor((liveClock.value - sampledAt) / 1000)) : null
})
const sampleStaleAfterSeconds = computed(() => Math.max(
  Number(displaySettings.value.staleSeconds) || 15,
  (Number(settings.value.collection?.fast_interval_seconds) || 30) * 2 + 10,
))
const connectionStatus = computed(() => {
  if (liveReadError.value) return { label: 'Dashboard data unavailable', className: 'offline' }
  if (snapshot.value.collector?.errors?.process_status) return { label: 'Collection degraded', className: 'offline' }
  if (sampleAgeSeconds.value === null) return { label: 'Waiting for first sample', className: 'offline' }
  const processConnected = snapshot.value.polls?.process_status?.connected ?? snapshot.value.connected
  if (processConnected === false) return { label: 'Controller offline', className: 'offline' }
  if (sampleAgeSeconds.value > sampleStaleAfterSeconds.value) return { label: 'Telemetry stale', className: 'offline' }
  return { label: 'Connected', className: 'ok' }
})
const counterPollLabel = computed(() => {
  const poll = snapshot.value.polls?.counters
  if (!poll?.time) return 'Waiting for first counter poll'
  const collectionError = snapshot.value.collector?.errors?.counters
  if (collectionError) return `Counter collection error: ${collectionError}`
  if (poll.connected === false) return `Counter poll offline · ${formatTimestamp(poll.time)}`
  if (poll.error) return `Counter poll error · ${formatTimestamp(poll.time)}`
  return `Last counter poll · ${formatTimestamp(poll.time)}`
})
const connected = computed(() => connectionStatus.value.className === 'ok')
const bannerAlarmItems = computed(() => alarmItems.value.filter((item) => item.title !== connectionStatus.value.label))
const showAlarmBanner = computed(() => bannerAlarmItems.value.length > 0 && alarmSettings.value.bannerEnabled)
const contextPoints = computed(() => catalog.value.registers.filter((item) => item.pilot_display_group === 'context'))
const faultPoint = computed(() => contextPoints.value.find((item) => item.pilot_dashboard_key === 'fault'))
const faultValue = computed(() => snapshot.value.values?.[faultPoint.value?.pilot_dashboard_key || 'fault']?.value)
const faultActive = computed(() => faultValue.value !== undefined && faultValue.value !== null && Number(faultValue.value) !== 0)
const faultLabel = computed(() => faultActive.value ? `Fault code ${faultValue.value}` : 'No active fault')
function warningRowsFor(register: RegisterDefinition | undefined, activeBits: number[]) {
  if (!register) return []
  const groupNumber = Number(register.key.slice(-1))
  return activeBits.map((bitIndex) => {
    const definition = register.bit_labels?.find((item) => item.bit_index === bitIndex)
    return {
      bitIndex,
      warningNumber: definition?.warning_number ?? (groupNumber - 1) * 16 + bitIndex + 1,
      groupTag: register.tag || register.key,
      registerKey: register.key,
      label: definition?.label || 'Unmapped warning bit',
    }
  })
}
const activeControllerWarnings = computed(() => {
  const poll = snapshot.value.polls?.warnings
  if (poll?.connected !== true || poll.error) return []
  return Object.entries(snapshot.value.warnings || {}).flatMap(([key, warning]) => {
    const register = catalog.value.registers.find((item) => item.key === key)
    return warningRowsFor(register, warning.decoded?.active_bits || [])
  })
})
const popupActiveWarnings = computed(() => {
  if (selected.value?.category !== 'warnings') return []
  const decoded = livePreview.value?.value
  const activeBits = Array.isArray(decoded?.active_bits) ? decoded.active_bits as number[] : []
  return warningRowsFor(selected.value, activeBits)
})
const alarmItems = computed<Array<{ severity: 'warning' | 'critical'; title: string; detail: string; registerKey?: string }>>(() => [
  ...(!connected.value && (processPollTime.value || liveReadError.value || snapshot.value.collector?.errors?.process_status) ? [{ severity: 'warning' as const, title: connectionStatus.value.label, detail: liveReadError.value ? 'The dashboard could not refresh live controller data.' : snapshot.value.collector?.errors?.process_status ? snapshot.value.collector.errors.process_status : sampleAgeSeconds.value === null ? 'No live values can be confirmed from the controller.' : `Last process/status poll was ${sampleAgeSeconds.value} seconds ago.` }] : []),
  ...(faultActive.value ? [{ severity: 'critical' as const, title: 'Active controller fault', detail: `Fault code ${snapshot.value.values?.fault?.value}` }] : []),
  ...activeControllerWarnings.value.map((warning) => ({
    severity: 'warning' as const,
    title: warning.label,
    detail: `${warning.groupTag} bit ${warning.bitIndex} (warning ${warning.warningNumber}) is active.`,
    registerKey: warning.registerKey,
  })),
  ...(connected.value && snapshot.value.polls?.warnings?.error ? [{
    severity: 'warning' as const,
    title: 'Warning status unavailable',
    detail: snapshot.value.polls.warnings.error,
  }] : []),
])
const trendDefinitions = computed(() => catalog.value.registers.filter((x) => (x.unit || x.metric) && (historyCounts.value[x.key] || 0) > 0))
const trendKey = ref('')
type TrendRange = '24h' | '7d' | '30d' | '90d' | '365d' | 'all'
// Both history pages use the same range choices, while each page loads its own data.
const historyRangeKey = ref<TrendRange>('24h')
const historyRanges: { key: TrendRange; label: string }[] = [
  { key: '24h', label: 'Last 24 hours' },
  { key: '7d', label: 'Last 7 days' },
  { key: '30d', label: 'Last 30 days' },
  { key: '90d', label: 'Last 90 days' },
  { key: '365d', label: 'Last 365 days' },
  { key: 'all', label: 'All retained history' },
]
const trendDefinition = computed(() => trendDefinitions.value.find((x) => x.key === trendKey.value))
const trendDisplayUnit = computed(() => {
  const unit = (trendDefinition.value?.unit || '').trim()
  return ['degf', 'degc'].includes(unit.toLowerCase()) ? `\u00b0${displaySettings.value.temperatureUnit}` : unit || 'Unit not specified'
})
const historyCoverage = computed(() => {
  const times = history.value.flatMap((item) => [
    new Date(item.source_start_utc || item.captured_at_utc).getTime(),
    new Date(item.source_end_utc || item.captured_at_utc).getTime(),
  ]).filter(Number.isFinite)
  if (!times.length) return 'No timestamp coverage available'
  const earliest = Math.min(...times)
  const latest = Math.max(...times)
  return `${formatTimestamp(new Date(earliest).toISOString())} to ${formatTimestamp(new Date(latest).toISOString())}`
})
const historyResolutionLabel = computed(() => {
  if (historyDownsampled.value) {
    const rangeResolution = historyResolutionSeconds.value
      ? `~${formatDuration(historyResolutionSeconds.value)} range bins`
      : ''
    const sourceResolutions = [...new Set(history.value
      .filter((item) => item.contains_rollup && item.source_resolution_seconds)
      .map((item) => Number(item.source_resolution_seconds)))]
    const rollupResolution = sourceResolutions.length
      ? `; rollup intervals up to ${formatDuration(Math.max(...sourceResolutions))}`
      : ''
    return `Averaged into ${rangeResolution}${rollupResolution} from ${historyRepresentedSamples.value.toLocaleString()} readings`
  }
  return `${history.value.length.toLocaleString()} points in selected range`
})
const liveMetrics = computed(() => catalog.value.registers.filter((item) => item.pilot_display_group === 'metric'))
const operationCounters = computed(() => catalog.value.registers.filter((item) => item.pilot_display_group === 'counter'))
const deliveryState = computed(() => {
  if (!delivery.value.enabled) return { label: 'Disabled', className: 'offline' }
  if (delivery.value.state === 'misconfigured') return { label: 'Needs configuration', className: 'alarm' }
  if (delivery.value.state === 'error') return { label: 'Attention required', className: 'alarm' }
  if (delivery.value.backlog_state === 'growing' || delivery.value.backlog_state === 'warning') return { label: 'Queue backlog', className: 'offline' }
  return { label: 'Ready', className: 'ok' }
})

function setView(next: View, refreshVisibleUpdates = true) {
  const updatePageWasVisible = updatePageVisible.value
  view.value = next
  location.hash = next
  if (next === 'trends' && !history.value.length) loadHistory()
  // Load transitions only when requested; the chart path stays independent of event history.
  if (next === 'events') loadDiscreteHistory()
  if (refreshVisibleUpdates && updatePageWasVisible && next === 'settings' && updatePageVisible.value) void loadUpdateStatus()
}
function openSettingsSection(section: SettingsSection) {
  const updatePageWasVisible = updatePageVisible.value
  settingsSection.value = section
  setView('settings', section === 'updates' && updatePageWasVisible)
}
// Keep the pause policy editable as structured condition rows, matching the backend policy model.
function addIngestionCondition() {
  settings.value.ingestion_pause.conditions.push({ register_key: 'network_pressure', operator: 'invalid', value: null })
}
function removeIngestionCondition(index: number) {
  settings.value.ingestion_pause.conditions.splice(index, 1)
}
async function saveIngestionPausePolicy() {
  settingsLoading.value = true
  settingsMessage.value = ''
  try {
    const result = await api<{ policy: Record<string, any> }>('/api/ingestion-pause-policy', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ policy: settings.value.ingestion_pause }),
    })
    settings.value.ingestion_pause = result.policy
    settingsMessage.value = 'Ingestion pause rules saved and applied on this Pi.'
    snapshot.value = await api<Snapshot>('/api/read')
  } catch (error) { settingsMessage.value = String(error) } finally { settingsLoading.value = false }
}
function openTrend(item: RegisterDefinition) {
  const trendsAlreadyVisible = view.value === 'trends'
  trendKey.value = item.key
  historyRangeKey.value = '24h'
  setView('trends')
  if (trendsAlreadyVisible || history.value.length) void loadHistory()
}
function formatTimestamp(value: unknown) {
  if (typeof value !== 'string' || !value) return value ?? '—'
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return value
  const options: Intl.DateTimeFormatOptions = {
    year: 'numeric', month: 'short', day: 'numeric',
    hour: 'numeric', minute: '2-digit', second: '2-digit', timeZoneName: 'short',
    hourCycle: displaySettings.value.timeFormat === '24h' ? 'h23' : 'h12',
  }
  try {
    return new Intl.DateTimeFormat('en-US', { ...options, timeZone: displaySettings.value.timeZone }).format(date)
  } catch {
    return new Intl.DateTimeFormat('en-US', options).format(date)
  }
}
function formatDuration(seconds: number) {
  if (seconds < 60) return `${seconds}s`
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`
  if (seconds < 86400) return `${Math.round(seconds / 3600)}h`
  return `${Math.round(seconds / 86400)}d`
}
async function readControllerClock() {
  if (controllerClockLoading.value) return
  controllerClockLoading.value = true
  controllerClockError.value = ''
  try {
    const result = await api<ControllerClockPayload>('/api/controller-clock')
    if (result.connected) {
      controllerClock.value = result
      controllerClockError.value = result.error || ''
    } else {
      controllerClockError.value = result.error || 'Controller clock is unavailable.'
    }
  } catch (error) {
    controllerClockError.value = `Could not read the controller clock: ${String(error)}`
  } finally {
    controllerClockLoading.value = false
  }
}
function selectedHistoryRange() {
  const end = Date.now()
  const retentionDays = Math.max(1, Number(settings.value.retention_days) || 365)
  const durationMs: Record<TrendRange, number> = {
    '24h': 24 * 60 * 60 * 1000,
    '7d': 7 * 24 * 60 * 60 * 1000,
    '30d': 30 * 24 * 60 * 60 * 1000,
    '90d': 90 * 24 * 60 * 60 * 1000,
    '365d': 365 * 24 * 60 * 60 * 1000,
    all: retentionDays * 24 * 60 * 60 * 1000,
  }
  return {
    start_utc: new Date(end - durationMs[historyRangeKey.value]).toISOString(),
    end_utc: new Date(end).toISOString(),
  }
}
function isValidTimeZone(value: unknown): value is string {
  if (typeof value !== 'string' || !value.trim()) return false
  try { new Intl.DateTimeFormat('en-US', { timeZone: value }).format(); return true } catch { return false }
}
function formatNumber(raw: unknown) {
  if (typeof raw !== 'number' || !Number.isFinite(raw)) return raw ?? '—'
  return raw.toFixed(1)
}
function formatTemperature(raw: unknown, sourceUnit?: string) {
  if (typeof raw !== 'number' || !Number.isFinite(raw)) return raw ?? '—'
  const targetUnit = displaySettings.value.temperatureUnit
  const unit = sourceUnit?.toLowerCase()
  let temperature = raw
  if (unit === 'degf' && targetUnit === 'C') temperature = (raw - 32) * 5 / 9
  else if (unit === 'degc' && targetUnit === 'F') temperature = raw * 9 / 5 + 32
  return `${temperature.toFixed(1)}° ${targetUnit}`
}
function registerDisplayName(item: RegisterDefinition) {
  const dashboardKey = item.pilot_dashboard_key || ''
  return operatorLabels.value[item.key]
    || (dashboardKey ? operatorLabels.value[dashboardKey] : '')
    || item.pilot_display_label
    || item.description
    || item.key
}
function registerDisplayNameForKey(key: string, fallback?: string | null) {
  const definition = catalog.value.registers.find((item) => item.key === key)
  return definition ? registerDisplayName(definition) : operatorLabels.value[key] || fallback || key
}
function value(key: string, fallback = '—') {
  const item = snapshot.value.values?.[key]
  if (!item) return fallback
  if (key === 'state' || key === 'mode') return item.decoded?.label ?? item.value ?? fallback
  if (key === 'discharge_temperature' || ['degf', 'degc'].includes(item.unit?.toLowerCase() || '')) return formatTemperature(item.value, item.unit)
  const formatted = formatNumber(item.value)
  return item.unit ? `${formatted} ${item.unit}` : formatted
}
function registerFreshness(key: string) {
  const sample = snapshot.value.values?.[key] || snapshot.value.counters?.[key]
  if (!sample?.sampled_at_utc) return 'Awaiting first read'
  const age = Math.max(0, Math.floor((liveClock.value - new Date(sample.sampled_at_utc).getTime()) / 1000))
  const definition = catalog.value.registers.find((item) => item.pilot_dashboard_key === key || item.key === key)
  const policy = definition?.collection_settings
  const interval = policy?.use_baseline === false && policy.poll_interval_seconds
    ? policy.poll_interval_seconds
    : settings.value.collection?.fast_interval_seconds || 30
  if (sample.status === 'error') return `Read error · last checked ${formatDuration(age)} ago`
  if (age > Math.max(15, interval * 2 + 10)) return `Stale · last read ${formatDuration(age)} ago`
  return `Updated ${formatDuration(age)} ago`
}
function contextValue(item: RegisterDefinition) {
  return item.pilot_dashboard_key === 'fault' ? faultLabel.value : value(item.pilot_dashboard_key || item.key)
}
function counter(key: string) {
  const item = snapshot.value.counters?.[key]
  if (!item) return '—'
  const definition = catalog.value.registers.find((register) => register.pilot_dashboard_key === key)
  if (definition?.unit?.toLowerCase() === 'minutes' && typeof item.raw === 'number' && Number.isFinite(item.raw)) {
    if (item.raw < 60) return `${item.raw} min`
    const selectedPrecision = Number(displaySettings.value.precision)
    const precision = Number.isFinite(selectedPrecision) ? Math.max(0, Math.min(4, Math.trunc(selectedPrecision))) : 2
    const hours = new Intl.NumberFormat('en-US', {
      minimumFractionDigits: precision,
      maximumFractionDigits: precision,
    }).format(item.raw / 60)
    return `${hours} h`
  }
  return item.formatted ?? item.value ?? '—'
}
function escapeHtml(value: unknown) { return String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c] || c)) }
async function refresh() {
  if (refreshActive) return
  refreshActive = true
  loading.value = true; dataError.value = ''
  try {
    const snapshotPromise = api<Snapshot>('/api/read')
    const deliveryPromise = api<DeliveryStatus>('/api/delivery')
    snapshot.value = await snapshotPromise
    liveClock.value = Date.now()
    liveReadError.value = ''
    delivery.value = await deliveryPromise
    if (!metadataLoaded) {
      const [catalogResult, available, settingsResult, labels] = await Promise.all([
        api<Catalog>('/api/registers'),
        api<{ registers: Record<string, number> }>('/api/history-available'),
        api<Record<string, any>>('/api/settings'),
        api<{ labels: Record<string, string> }>('/api/operator-labels'),
      ])
      catalog.value = catalogResult
      historyCounts.value = available.registers || {}
      settings.value = settingsResult
      identityForm.value = {
        name: settingsResult.connection?.compressor_name || '',
        model: settingsResult.connection?.compressor_model || '',
        serial_number: settingsResult.connection?.compressor_serial_number || '',
      }
      operatorLabels.value = { ...operatorLabels.value, ...(labels.labels || {}) }
      metadataLoaded = true
    }
    if (!trendKey.value) trendKey.value = ['package_discharge_pressure', 'sump_pressure', 'package_current', 'package_power'].find((key) => trendDefinitions.value.some((x) => x.key === key)) || trendDefinitions.value[0]?.key || ''
    if (view.value === 'trends') await loadHistory()
    if (view.value === 'events') await loadDiscreteHistory()
  } catch (error) { dataError.value = String(error) } finally { loading.value = false; refreshActive = false }
}
function formatCommitDate(value?: string) {
  if (!value) return 'Date unavailable'
  return formatTimestamp(value)
}
async function refreshLiveSnapshot() {
  liveClock.value = Date.now()
  if (liveRequestActive) return
  liveRequestActive = true
  try {
    const [snapshotResult, deliveryResult] = await Promise.allSettled([
      api<Snapshot>('/api/read'),
      api<DeliveryStatus>('/api/delivery'),
    ])
    if (snapshotResult.status === 'rejected') throw snapshotResult.reason
    const nextSnapshot = snapshotResult.value
    snapshot.value = nextSnapshot
    liveClock.value = Date.now()
    liveReadError.value = ''
    if (deliveryResult.status === 'fulfilled') delivery.value = deliveryResult.value
  } catch (error) {
    // Keep the last values visible, but make the failed refresh explicit.
    liveReadError.value = String(error)
  } finally {
    liveRequestActive = false
  }
}
async function saveSettings() {
  settingsLoading.value = true; settingsMessage.value = ''
  try {
    settings.value = await api<Record<string, any>>('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ collection: settings.value.collection }) })
    settingsMessage.value = 'Collection settings applied to the running collector.'
    snapshot.value = await api<Snapshot>('/api/read')
  } catch (error) { settingsMessage.value = String(error) } finally { settingsLoading.value = false }
}
async function saveIdentity() {
  settingsLoading.value = true; settingsMessage.value = ''
  try {
    const result = await api<{ identity: { name: string; model: string | null; serial_number: string | null } }>('/api/identity', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(identityForm.value),
    })
    identityForm.value = {
      name: result.identity.name,
      model: result.identity.model || '',
      serial_number: result.identity.serial_number || '',
    }
    settings.value.connection = {
      ...settings.value.connection,
      compressor_name: result.identity.name,
      compressor_model: result.identity.model,
      compressor_serial_number: result.identity.serial_number,
    }
    settingsMessage.value = 'Compressor identity saved on this Pi.'
  } catch (error) { settingsMessage.value = String(error) } finally { settingsLoading.value = false }
}
async function purgeHistory() {
  const days = Number(settings.value.retention_days || 365)
  if (!window.confirm(`Delete recorded history older than ${days} days? This cannot be undone.`)) return
  try {
    const result = await api<{ deleted: number }>('/api/database-maintenance', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'purge', retention_days: days }) })
    settingsMessage.value = `Removed ${result.deleted} old history records.`
    settings.value = await api<Record<string, any>>('/api/settings')
  } catch (error) { settingsMessage.value = String(error) }
}
async function purgeAllHistory() {
  const confirmed = window.confirm('Permanently delete all locally recorded observations, trend rollups, poll history, alarm history, and queued exports for this compressor? Already exported remote data is unaffected. New records will be saved while Save data is enabled. This cannot be undone.')
  if (!confirmed) return
  try {
    const result = await api<{ deleted: number }>('/api/database-maintenance', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'purge_all' }) })
    settingsMessage.value = `Removed ${result.deleted} local history records and queued exports.`
    settings.value = await api<Record<string, any>>('/api/settings')
  } catch (error) { settingsMessage.value = String(error) }
}
function saveDisplaySettings() {
  if (!isValidTimeZone(displaySettings.value.timeZone)) displaySettings.value.timeZone = systemTimeZone
  if (displaySettings.value.timeFormat !== '12h' && displaySettings.value.timeFormat !== '24h') displaySettings.value.timeFormat = '12h'
  localStorage.setItem('sullairlink.display', JSON.stringify(displaySettings.value))
  settingsMessage.value = 'Display preferences saved on this browser.'
}
function saveAlarmSettings() { localStorage.setItem('sullairlink.alarm', JSON.stringify(alarmSettings.value)); settingsMessage.value = 'Alarm presentation preferences saved on this browser.' }
async function loadHistory() {
  const requestId = ++historyRequestId
  historyLoading.value = true
  historyError.value = ''
  const requestedRange = selectedHistoryRange()
  // Clear the prior metric/range immediately so its line cannot appear under the new heading.
  // Reset the summary fields too; they describe the observations below, not the request in flight.
  history.value = []
  historyRange.value = requestedRange
  historyResolutionSeconds.value = null
  historyRepresentedSamples.value = 0
  historyDownsampled.value = false
  historyGapThresholdSeconds.value = null
  counterHistoryEvents.value = []
  counterHistoryEventsTruncated.value = false
  try {
    if (!trendKey.value) return
    const query = new URLSearchParams({ key: trendKey.value, start: requestedRange.start_utc, end: requestedRange.end_utc })
    const result = await api<HistoryPayload>(`/api/history?${query.toString()}`)
    // A slower response for an earlier selection must never replace the currently requested data.
    if (requestId !== historyRequestId) return
    history.value = result.observations || []
    historyError.value = result.error || ''
    historyRange.value = result.range || requestedRange
    historyResolutionSeconds.value = result.resolution_seconds ?? null
    historyRepresentedSamples.value = result.represented_sample_count || 0
    historyDownsampled.value = Boolean(result.downsampled)
    historyGapThresholdSeconds.value = result.gap_threshold_seconds ?? null
    counterHistoryEvents.value = result.counter_events || []
    counterHistoryEventsTruncated.value = Boolean(result.counter_events_truncated)
    historyRange.value = requestedRange
  } catch (error) {
    if (requestId !== historyRequestId) return
    history.value = []
    counterHistoryEvents.value = []
    counterHistoryEventsTruncated.value = false
    historyError.value = String(error)
    historyRange.value = requestedRange
    historyResolutionSeconds.value = null
    historyRepresentedSamples.value = 0
    historyDownsampled.value = false
    historyGapThresholdSeconds.value = null
  } finally {
    if (requestId === historyRequestId) historyLoading.value = false
  }
}
async function loadDiscreteHistory() {
  // Keep the potentially larger transition query off the numeric chart's critical path.
  const requestId = ++discreteHistoryRequestId
  const requestedRange = selectedHistoryRange()
  discreteHistoryLoading.value = true
  discreteHistoryError.value = ''
  discreteHistory.value = []
  discreteHistoryTruncated.value = false
  discreteHistoryRange.value = requestedRange
  try {
    const query = new URLSearchParams({ start: requestedRange.start_utc, end: requestedRange.end_utc })
    const result = await api<DiscreteHistoryPayload>(`/api/discrete-history?${query.toString()}`)
    if (requestId !== discreteHistoryRequestId) return
    discreteHistory.value = result.events || []
    discreteHistoryTruncated.value = Boolean(result.truncated)
    discreteHistoryError.value = result.error || ''
  } catch (error) {
    if (requestId !== discreteHistoryRequestId) return
    discreteHistory.value = []
    discreteHistoryTruncated.value = false
    discreteHistoryError.value = String(error)
  } finally {
    if (requestId === discreteHistoryRequestId) discreteHistoryLoading.value = false
  }
}
function formatDiscreteValue(value: Record<string, unknown> | null, status: string | null) {
  if (!value) return status && status !== 'ok' ? `Unavailable (${status})` : '—'
  const label = typeof value.label === 'string' ? value.label : ''
  const raw = value.raw
  if (label && raw !== undefined) return `${label} (code ${String(raw)})`
  if (label) return label
  return JSON.stringify(value)
}
function counterEventLabel(eventType: CounterHistoryEvent['event_type']) {
  const labels: Record<CounterHistoryEvent['event_type'], string> = {
    counter_reset: 'Counter decreased (reset candidate)',
    counter_rollover: 'Likely 32-bit counter rollover',
    invalid_read: 'Invalid counter read',
    read_recovered: 'Counter read recovered',
    possible_controller_replacement: 'Possible controller reset or replacement',
  }
  return labels[eventType]
}
function counterEventValues(event: CounterHistoryEvent) {
  if (event.previous_value === null && event.current_value === null) return 'Unavailable'
  const formatCounterValue = (value: number | null) => value === null ? '—' : value.toLocaleString()
  return `${formatCounterValue(event.previous_value)} → ${formatCounterValue(event.current_value)}`
}
async function toggleLogging(enabled: boolean) { snapshot.value = await api<Snapshot>('/api/logging', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled }) }) }
async function openRegister(item: RegisterDefinition, configureCollection = false) {
  selected.value = item
  registerCollectionPolicy.value = item.collection_settings ? { ...item.collection_settings } : {
    enabled: false, use_baseline: true, poll_interval_seconds: null, save_mode: 'timer',
    save_interval_seconds: null, change_threshold: 0, trigger_operator: 'above', trigger_value: 0,
  }
  if (configureCollection && registerCollectionPolicy.value) registerCollectionPolicy.value.enabled = true
  registerCollectionMessage.value = ''
  displayNameInput.value = registerDisplayName(item)
  displayNameEditing.value = false
  displayNameMessage.value = ''
  await refreshRegisterPreview(item)
}
function configureRegisterCollection(item: RegisterDefinition) {
  void openRegister(item, true)
}
async function saveRegisterCollectionPolicy() {
  if (!selected.value || !registerCollectionPolicy.value) return
  const registerKey = selected.value.key
  registerCollectionSaving.value = true
  registerCollectionMessage.value = ''
  try {
    const result = await api<{ settings: RegisterCollectionSettings }>('/api/register-collection-settings', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ register_key: registerKey, settings: registerCollectionPolicy.value }),
    })
    registerCollectionPolicy.value = result.settings
    const updated = { ...selected.value, collection_settings: result.settings }
    selected.value = updated
    catalog.value.registers = catalog.value.registers.map((item) => item.key === registerKey ? updated : item)
    registerCollectionMessage.value = 'Collection policy saved on this device.'
  } catch (error) {
    registerCollectionMessage.value = String(error)
  } finally {
    registerCollectionSaving.value = false
  }
}
function beginDisplayNameEdit() {
  if (!selected.value) return
  displayNameInput.value = registerDisplayName(selected.value)
  displayNameEditing.value = true
  displayNameMessage.value = ''
}
function cancelDisplayNameEdit() {
  if (selected.value) displayNameInput.value = registerDisplayName(selected.value)
  displayNameEditing.value = false
  displayNameMessage.value = ''
}
function modbusFunctionDisplay(register: RegisterDefinition) {
  if (register.function_code == null) return 'Not validated'
  const code = String(register.function_code).padStart(2, '0')
  return `${code} — ${register.function_description || 'Description unavailable'}`
}
async function refreshRegisterPreview(item: RegisterDefinition) {
  livePreview.value = null
  previewLoading.value = true
  try { livePreview.value = await api<Record<string, any>>(`/api/register-preview?key=${encodeURIComponent(item.key)}`) }
  finally { previewLoading.value = false }
}
async function saveDisplayName() {
  if (!selected.value) return
  const register = selected.value
  const registerKey = register.key
  const submittedName = displayNameInput.value.trim()
  displayNameSaving.value = true
  displayNameMessage.value = ''
  try {
    // Overrides are keyed by immutable catalog identity so names follow a point across every view.
    const result = await api<{ labels: Record<string, string> }>('/api/operator-labels', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ labels: { [registerKey]: submittedName } }),
    })
    operatorLabels.value = { ...defaultOperatorLabels, ...result.labels }
    if (selected.value?.key === registerKey) displayNameInput.value = registerDisplayName(register)
    displayNameMessage.value = submittedName
      ? 'Display name saved to this SullairLink installation.'
      : 'Display name override removed; showing the pilot label or catalog description.'
    displayNameEditing.value = false
  } catch (error) {
    displayNameMessage.value = `Could not save display name: ${String(error)}`
  } finally {
    displayNameSaving.value = false
  }
}
function closeModal() {
  if (
    displayNameEditing.value
    && displayNameInput.value.trim() !== (selected.value ? registerDisplayName(selected.value) : '')
    && !window.confirm('Discard unsaved display-name changes?')
  ) return
  selected.value = null
  livePreview.value = null
  displayNameEditing.value = false
}

function handleHashChange() {
  const requested = location.hash.slice(1)
  if (requested === 'diagnostics') {
    view.value = 'overview'
    location.hash = 'overview'
    return
  }
  if (requested === 'identity') {
    settingsSection.value = 'equipment'
    view.value = 'settings'
    location.hash = 'settings'
    return
  }
  if (requested === 'ingestion' || requested === 'delivery' || requested === 'updates') {
    const updatePageWasVisible = updatePageVisible.value
    settingsSection.value = requested
    view.value = 'settings'
    location.hash = 'settings'
    if (requested === 'updates' && updatePageWasVisible) void loadUpdateStatus()
    return
  }
  const next = requested as View
  if (views.includes(next)) {
    const updatePageWasVisible = updatePageVisible.value
    const viewChanged = next !== view.value
    view.value = next
    if (viewChanged && next === 'trends' && !history.value.length) void loadHistory()
    if (viewChanged && next === 'events') void loadDiscreteHistory()
    if (updatePageWasVisible && next === 'settings' && updatePageVisible.value) void loadUpdateStatus()
  }
}

onMounted(() => {
  try {
    const savedDisplay = JSON.parse(localStorage.getItem('sullairlink.display') || '{}')
    displaySettings.value = { ...displaySettings.value, ...savedDisplay }
    // Ignore stale or manually edited values so every formatter receives a supported hour cycle.
    if (displaySettings.value.timeFormat !== '12h' && displaySettings.value.timeFormat !== '24h') displaySettings.value.timeFormat = '12h'
    if (!isValidTimeZone(displaySettings.value.timeZone)) displaySettings.value.timeZone = systemTimeZone
    else if (!timeZoneIds.value.includes(displaySettings.value.timeZone)) timeZoneIds.value.push(displaySettings.value.timeZone)
    alarmSettings.value = { ...alarmSettings.value, ...JSON.parse(localStorage.getItem('sullairlink.alarm') || '{}') }
  } catch {}
  // Preserve legacy deep links while allowing the new policy page to open directly.
  if (initialHash === 'delivery' || initialHash === 'updates' || initialHash === 'identity') location.hash = 'settings'
  if (initialHash === 'diagnostics') location.hash = 'overview'
  window.addEventListener('hashchange', handleHashChange)
  refresh()
  liveTimer = window.setInterval(refreshLiveSnapshot, LIVE_REFRESH_MS)
  void readControllerClock()
  const delayToNextMinute = CONTROLLER_CLOCK_REFRESH_MS - (Date.now() % CONTROLLER_CLOCK_REFRESH_MS)
  controllerClockTimer = window.setTimeout(() => {
    void readControllerClock()
    controllerClockTimer = window.setInterval(readControllerClock, CONTROLLER_CLOCK_REFRESH_MS)
  }, delayToNextMinute)
})

onBeforeUnmount(() => {
  window.removeEventListener('hashchange', handleHashChange)
  if (liveTimer !== undefined) window.clearInterval(liveTimer)
  if (controllerClockTimer !== undefined) window.clearInterval(controllerClockTimer)
})
</script>

<template>
  <div class="shell">
    <aside class="side"><div class="brand-lockup"><img class="brand-logo" :src="logoUrl" alt=""><div><div class="brand">SULLAIRLINK</div><div class="side-sub">Operations monitor</div></div></div><nav aria-label="Main navigation"><div class="nav-group"><span class="nav-heading">Monitor</span><a v-for="item in primaryViews" :key="item" :class="{ active: view === item }" :aria-current="view === item ? 'page' : undefined" :href="`#${item}`">{{ pageInfo[item][0] }}</a></div><div class="nav-group"><span class="nav-heading">Troubleshoot</span><a v-for="item in diagnosticViews" :key="item" :class="{ active: view === item }" :aria-current="view === item ? 'page' : undefined" :href="`#${item}`">{{ pageInfo[item][0] }}</a></div><div class="nav-group nav-utility"><a :class="{ active: view === 'settings' }" :aria-current="view === 'settings' ? 'page' : undefined" href="#settings">Settings</a></div></nav><div class="side-foot">
      <div class="side-clock" aria-label="Controller clock">
        <small>Controller clock (timezone unknown)</small>
        <strong>{{ controllerClockParts.time }}</strong>
        <span>{{ controllerClockParts.date }}</span>
        <small class="side-clock-note">Controller time; timezone not reported</small>
        <small class="side-clock-age">{{ controllerClockFreshness }}</small>
      </div>
      <div class="side-sample">
        <small>Last process/status sample</small>
        <span>{{ formatTimestamp(processPollTime || '') || 'No data yet' }}</span>
        <span class="side-sample-age">{{ sampleAgeSeconds === null ? 'Awaiting first sample' : `${sampleAgeSeconds}s old` }}</span>
      </div>
    </div></aside>
    <main class="main"><header class="top"><div><h1>{{ title }}</h1><p>{{ subtitle }}</p></div><div class="top-actions"><span class="pill" :class="connectionStatus.className" role="status" aria-live="polite">{{ connectionStatus.label }}<template v-if="sampleAgeSeconds !== null && !liveReadError"> · {{ sampleAgeSeconds < 60 ? `${sampleAgeSeconds}s ago` : `${Math.floor(sampleAgeSeconds / 60)}m ago` }}</template></span><button type="button" @click="refresh" :disabled="loading" aria-label="Refresh dashboard data">{{ loading ? 'Refreshing…' : 'Refresh' }}</button></div></header>
      <div v-if="updateReloading" class="notice update-reload-notice" role="status" aria-live="polite">Update installed. Reloading the dashboard…</div>
      <div v-if="dataError" class="notice">{{ dataError }}</div>
      <div v-if="showAlarmBanner" class="alarm-banner" role="status"><div><strong>{{ bannerAlarmItems.length }} fault or warning{{ bannerAlarmItems.length === 1 ? '' : 's' }}</strong><span>{{ bannerAlarmItems[0].title }} · {{ bannerAlarmItems[0].detail }}</span></div><button class="alarm-link" @click="setView('alarms')">Open alarm summary</button></div>
      <RegisterExplorer
        v-show="view === 'registers'"
        :registers="catalog.registers"
        :display-names="operatorLabels"
        :fast-interval-seconds="settings.collection.fast_interval_seconds"
        @select="openRegister"
        @configure-collection="configureRegisterCollection"
      />
      <DriveDiagnostics
        v-if="view === 'drive'"
        :registers="catalog.registers"
        :display-names="operatorLabels"
        :time-zone="displaySettings.timeZone"
        :time-format="displaySettings.timeFormat"
      />
      <SequenceDiagnostics
        v-if="view === 'sequence'"
        :registers="catalog.registers"
        :display-names="operatorLabels"
        :time-zone="displaySettings.timeZone"
        :time-format="displaySettings.timeFormat"
      />
      <section v-if="view === 'alarms'"><div class="card"><div class="section-head"><div><div class="eyebrow">Current status</div><h2>Active abnormal conditions</h2></div><span class="pill" :class="alarmItems.length ? 'alarm' : 'ok'">{{ alarmItems.length ? `${alarmItems.length} active` : 'No active warnings, faults, or communication failures' }}</span></div><p class="muted alarm-summary-context">Current process/status sample: {{ processPollTime ? formatTimestamp(processPollTime) : 'not available' }} · {{ connectionStatus.label }}</p><div v-if="alarmItems.length" class="alarm-list"><div v-for="item in alarmItems" :key="`${item.title}:${item.detail}`" class="alarm-row" :class="item.severity"><span class="alarm-symbol"><CircleAlert v-if="item.severity === 'critical'" :size="16" :stroke-width="2" aria-hidden="true" /><TriangleAlert v-else :size="16" :stroke-width="2" aria-hidden="true" /></span><div class="alarm-row-content"><strong>{{ item.title }}</strong><p>{{ item.detail }}</p><small>Confirm the current controller and source reading before taking action.</small><button v-if="item.severity === 'critical'" type="button" class="alarm-source-link" @click="setView('events')">Review fault transitions</button><button v-else-if="item.registerKey" type="button" class="alarm-source-link" @click="openRegister(catalog.registers.find((register) => register.key === item.registerKey)!)">Open source register</button></div></div></div><div v-else class="empty"><h3>Normal monitoring state</h3><p>No controller fault or communication failure is currently reported.</p></div></div></section>
      <section v-if="view === 'overview'">
        <div class="card status-card">
          <div class="section-head">
            <div>
              <div class="eyebrow">Current operating picture</div>
              <h2>{{ settings.connection.compressor_name || 'Not set' }}</h2>
              <div class="muted">{{ settings.connection.compressor_model || 'Model not entered' }} | Serial {{ settings.connection.compressor_serial_number || 'Not entered' }} | STS profile</div>
            </div>
          </div>
          <div class="muted">Last process/status poll: {{ processPollTime ? formatTimestamp(processPollTime) : 'Waiting for first poll' }} · Live values refresh automatically.</div>
        </div>
        <div class="context-strip">
          <div v-for="item in contextPoints" :key="item.key"><span class="context-label">{{ registerDisplayName(item) }}</span><strong :class="{ 'alarm-text': item.pilot_dashboard_key === 'fault' && faultActive }">{{ contextValue(item) }}</strong><small>{{ registerFreshness(item.pilot_dashboard_key || item.key) }}</small></div>
        </div>
        <div class="section-title-row"><div><h2>Process readings</h2><p class="muted">Select a reading to open its 24-hour history.</p></div></div>
        <div class="grid metrics">
          <button v-for="item in liveMetrics" :key="item.key" type="button" class="card metric-card" :aria-label="`${registerDisplayName(item)}: ${value(item.pilot_dashboard_key || item.key)}. ${registerFreshness(item.pilot_dashboard_key || item.key)}. Open 24-hour trend`" @click="openTrend(item)">
            <div class="metric-label">{{ registerDisplayName(item) }}</div>
            <div class="metric-value">{{ value(item.pilot_dashboard_key || item.key) }}</div>
            <small class="metric-meta">{{ registerFreshness(item.pilot_dashboard_key || item.key) }}</small>
            <small class="metric-action">Open 24-hour trend <span aria-hidden="true">→</span></small>
          </button>
        </div>
        <div class="grid cols overview-secondary-grid">
          <div class="card list">
            <h2>Tracked usage counters</h2><p class="muted" role="status">{{ counterPollLabel }}</p>
            <button v-for="item in operationCounters" :key="item.key" type="button" class="row counter-row" :aria-label="`${registerDisplayName(item)}: ${counter(item.pilot_dashboard_key || item.key)}. ${registerFreshness(item.pilot_dashboard_key || item.key)}. Open trend`" @click="openTrend(item)"><span>{{ registerDisplayName(item) }}<small>{{ registerFreshness(item.pilot_dashboard_key || item.key) }}</small></span><strong>{{ counter(item.pilot_dashboard_key || item.key) }}</strong></button>
          </div>
          <div class="card">
            <div class="section-head"><h2>Telemetry export</h2><span class="pill" :class="deliveryState.className">{{ deliveryState.label }}</span></div>
            <div class="kv">
              <div><small>Pending events</small><strong>{{ delivery.queue?.pending || 0 }}</strong></div>
              <div><small>Failed events</small><strong>{{ delivery.queue?.failed || 0 }}</strong></div>
              <div><small>Acknowledged</small><strong>{{ delivery.queue?.acknowledged || 0 }}</strong></div>
              <div><small>Last successful export</small><strong>{{ delivery.last_success_at_utc ? formatTimestamp(delivery.last_success_at_utc) : 'None' }}</strong></div>
            </div>
            <div v-if="delivery.backlog_state === 'growing' || delivery.backlog_state === 'warning'" class="queue-warning" role="status">Export backlog needs attention: {{ (delivery.queue?.pending || 0) + (delivery.queue?.failed || 0) }} events are waiting. Retries are backing off; check the endpoint and network.</div>
            <div v-else-if="delivery.backlog_state === 'recovering'" class="queue-recovery" role="status">Export backlog is recovering: {{ (delivery.queue?.pending || 0) + (delivery.queue?.failed || 0) }} events remain. The warning clears at {{ delivery.backlog_recovery_threshold }} events.</div>
            <div class="toolbar"><button @click="openSettingsSection('delivery')">Data export settings and queue</button></div>
          </div>
        </div>
      </section>
      <section v-else-if="view === 'trends'">
        <div v-if="trendDefinitions.length" class="toolbar trend-toolbar">
          <label class="trend-select-label">Trend metric<select v-model="trendKey" @change="loadHistory"><option v-for="item in trendDefinitions" :key="item.key" :value="item.key">{{ registerDisplayName(item) }}</option></select></label>
          <label class="trend-select-label">Time range<select v-model="historyRangeKey" @change="loadHistory"><option v-for="item in historyRanges" :key="item.key" :value="item.key">{{ item.label }}</option></select></label>
          <button type="button" @click="loadHistory" :disabled="historyLoading">{{ historyLoading ? 'Loading history…' : 'Refresh history' }}</button>
          <span class="pill" aria-live="polite">{{ historyCounts[trendKey] || 0 }} available samples</span>
        </div>
        <div v-if="trendDefinitions.length" class="card trend-card">
          <div class="section-head trend-section-head">
            <div><h2>{{ trendDefinition?.description || 'Trend' }}</h2><p class="muted">Requested: {{ historyRange ? `${formatTimestamp(historyRange.start_utc)} to ${formatTimestamp(historyRange.end_utc)}` : '—' }} · Returned: {{ historyCoverage }}</p></div>
            <div class="trend-summary"><span class="pill">{{ trendDisplayUnit }}</span><span class="muted">{{ historyResolutionLabel }}</span></div>
          </div>
          <div v-if="historyError" class="notice" role="alert">{{ historyError }}</div>
          <TrendChart :observations="history" :loading="historyLoading" :unit="trendDefinition?.unit" :temperature-unit="displaySettings.temperatureUnit" :time-zone="displaySettings.timeZone" :time-format="displaySettings.timeFormat" />
          <p class="muted trend-gap-note">Shading shows the contributing minimum to maximum; interval averages are placed at the midpoint of their represented time span. Counter trends use the last valid sample in each display bucket. Line breaks mark counter resets, rollovers, invalid reads, offline polls, or gaps longer than {{ historyGapThresholdSeconds ? `${formatDuration(historyGapThresholdSeconds)} (${(historyGapThresholdSeconds / 60).toFixed(1)} minutes)` : 'the expected interval' }}. No values are interpolated.</p>
          <section v-if="trendDefinition?.category === 'minute_meters_and_counters'" class="counter-history-card" aria-labelledby="counter-history-heading">
            <div class="section-head"><div><h3 id="counter-history-heading">Counter events</h3><p class="muted">Decreases are recorded as discontinuities, not usage. A possible controller replacement is inferred from simultaneous counter decreases and cannot be confirmed from these registers alone.</p></div><span class="pill">{{ counterHistoryEvents.length.toLocaleString() }} events</span></div>
            <div v-if="counterHistoryEvents.length" class="table-wrap">
              <table><thead><tr><th>Time</th><th>Event</th><th>Previous → current</th><th>Detection notes</th></tr></thead>
                <tbody><tr v-for="event in counterHistoryEvents" :key="event.id"><td>{{ formatTimestamp(event.captured_at_utc) }}</td><td>{{ counterEventLabel(event.event_type) }}</td><td>{{ counterEventValues(event) }} {{ event.unit || '' }}</td><td>{{ String(event.details.detection || event.details.reason || '') }}</td></tr></tbody>
              </table>
            </div>
            <p v-else class="muted">No counter discontinuities or invalid-read transitions were recorded in this range.</p>
            <p v-if="counterHistoryEventsTruncated" class="muted" role="status">Counter event history is capped at 5,000 events for this range.</p>
          </section>
        </div>
        <div v-else class="card empty"><h2>No recorded trends</h2><p>Numeric history has not been recorded for any trend-capable register yet.</p></div>
      </section>
      <section v-else-if="view === 'events'">
        <div class="toolbar trend-toolbar">
          <label class="trend-select-label">Time range<select v-model="historyRangeKey" @change="loadDiscreteHistory"><option v-for="item in historyRanges" :key="item.key" :value="item.key">{{ item.label }}</option></select></label>
          <button type="button" @click="loadDiscreteHistory" :disabled="discreteHistoryLoading">{{ discreteHistoryLoading ? 'Loading events...' : 'Refresh events' }}</button>
          <span class="pill" aria-live="polite">{{ discreteHistory.length.toLocaleString() }} events</span>
        </div>
        <div v-if="discreteHistoryRange" class="muted">Requested: {{ formatTimestamp(discreteHistoryRange.start_utc) }} to {{ formatTimestamp(discreteHistoryRange.end_utc) }}</div>
        <section class="card discrete-history-card" aria-labelledby="discrete-history-heading">
          <div class="section-head">
            <div><h2 id="discrete-history-heading">Structured register transitions</h2><p class="muted">Recorded changes and quality transitions for decoded state, fault, bit, and identity values. These records are historical context and do not imply an active alarm.</p></div>
            <span class="pill">{{ discreteHistory.length.toLocaleString() }} events</span>
          </div>
          <div v-if="discreteHistoryError" class="notice" role="alert">{{ discreteHistoryError }}</div>
          <p v-else-if="discreteHistoryLoading" class="muted" role="status">Loading transition history...</p>
          <div v-else-if="discreteHistory.length" class="table-wrap">
            <table>
              <thead><tr><th>Time</th><th>Point</th><th>Previous → new value</th><th>Quality</th><th>Event</th><th>Decoder / catalog</th></tr></thead>
              <tbody>
                <tr v-for="event in discreteHistory" :key="event.id">
                  <td>{{ formatTimestamp(event.captured_at_utc) }}</td>
                  <td><strong>{{ registerDisplayNameForKey(event.register_key, event.description) }}</strong><br /><small>{{ event.register_key }}</small></td>
                  <td>{{ formatDiscreteValue(event.previous_value, event.previous_status) }} → {{ formatDiscreteValue(event.new_value, event.status) }}</td>
                  <td>{{ event.previous_status || '—' }} → {{ event.status }}<span v-if="event.error_code"> ({{ event.error_code }})</span></td>
                  <td>{{ event.event_type.replace('_', ' ') }}</td>
                  <td>{{ event.decoder }}<br /><small>{{ event.catalog_version }}</small></td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else class="muted">No structured register transitions were recorded in this time range.</p>
          <p v-if="discreteHistoryTruncated" class="muted" role="status">Showing the latest 5,000 events in this range. Narrow the selected time range to see earlier transitions.</p>
          <p class="muted discrete-retention-note">Transition history follows the configured total history retention period. Each entry keeps event time, prior/new decoded value, quality, raw words, decoder, and catalog version.</p>
        </section>
      </section>
      <section v-else-if="view === 'settings'">
        <nav class="settings-tabs" aria-label="Settings sections">
          <button v-for="item in settingsSections" :key="item.key" type="button" :aria-current="settingsSection === item.key ? 'page' : undefined" :class="{ active: settingsSection === item.key }" @click="openSettingsSection(item.key)">{{ item.label }}</button>
        </nav>

        <div v-if="settingsSection === 'equipment'" class="settings-grid">
          <div class="card">
            <h2>Compressor identity</h2>
            <p class="muted">Enter the compressor nameplate information. These values are saved on this Pi and sent with telemetry; they are not read from the controller.</p>
            <div class="form-grid">
              <label>Asset name<input v-model="identityForm.name" type="text" maxlength="120" required></label>
              <label>Model<input v-model="identityForm.model" type="text" maxlength="120"></label>
              <label>Nameplate serial number<input v-model="identityForm.serial_number" type="text" maxlength="80"></label>
            </div>
            <button :disabled="settingsLoading || !identityForm.name.trim()" @click="saveIdentity">{{ settingsLoading ? 'Saving...' : 'Save compressor identity' }}</button>
          </div>
          <div class="card">
            <h2>Controller connection</h2>
            <p class="muted">Read-only connection profile for this Pi.</p>
            <div class="kv">
              <div><small>Host</small><strong>{{ settings.connection.host || '-' }}</strong></div>
              <div><small>Port</small><strong>{{ settings.connection.port || '-' }}</strong></div>
              <div><small>Device ID</small><strong>{{ settings.connection.device_id || '-' }}</strong></div>
              <div><small>Profile</small><strong>{{ settings.connection.register_profile || '-' }}</strong></div>
            </div>
            <button @click="refresh">Test connection</button>
          </div>
        </div>

        <div v-else-if="settingsSection === 'collection'" class="settings-grid">
          <div class="card">
            <h2>Data collection</h2><p class="muted">Runtime collector settings. Changes affect local polling only.</p>
            <div class="form-grid">
              <label>Baseline poll interval (seconds)<input v-model.number="settings.collection.fast_interval_seconds" type="number" min="1" max="60"></label>
              <label>Connection timeout (seconds)<input v-model.number="settings.collection.timeout_seconds" type="number" min="0.5" max="10" step="0.5"></label>
            </div>
            <p class="muted">Registers set to use the baseline are read at this interval. Individual register overrides are configured in Registry Explorer.</p>
            <button @click="saveSettings">{{ settingsLoading ? 'Applying...' : 'Apply collection settings' }}</button>
          </div>
          <div class="card">
            <h2>Recording and history</h2><p class="muted">Recording changes local SQLite storage only; it never writes to the compressor.</p>
            <label class="switch inline-toggle"><span>Save data</span><input type="checkbox" role="switch" v-model="settings.collection.recording_enabled"></label>
            <div class="form-grid"><label>Retention period (days)<input v-model.number="settings.retention_days" type="number" min="1" max="3650"></label></div>
            <div class="kv">
              <div><small>Database path</small><strong>{{ settings.database.path || '-' }}</strong></div>
              <div><small>Database size</small><strong>{{ settings.database.size_bytes || 0 }} bytes</strong></div>
              <div><small>Recorded observations</small><strong>{{ settings.database.tables?.register_observations || 0 }}</strong></div>
            </div>
            <div class="history-actions">
              <div class="history-action-row">
                <div class="history-action-copy">
                  <strong>Purge older history</strong>
                  <p class="muted">Remove records older than the retention period above.</p>
                </div>
                <button @click="purgeHistory">Purge older history</button>
              </div>
              <div class="history-action-row history-action-danger">
                <div class="history-action-copy">
                  <strong>Purge all local history</strong>
                  <p class="muted">Deletes observations, trends, polls, alarms, and queued exports. Compressor identity and settings stay intact; exported data is unaffected.</p>
                </div>
                <button class="danger-action" @click="purgeAllHistory">Purge all local history</button>
              </div>
            </div>
          </div>
        </div>

        <!-- These editable rows are the actual pause inputs; defaults remain adjustable as field evidence accumulates. -->
        <div v-else-if="settingsSection === 'ingestion'" class="settings-grid">
          <div class="card">
            <h2>Ingestion pause rules</h2>
            <p class="muted">When a rule matches, the Pi stops storing and exporting routine measurements. It continues polling only the selected registers to detect recovery. Pause and resume are sent as transition events.</p>
            <label class="switch inline-toggle"><span>Enable pause rules</span><input v-model="settings.ingestion_pause.enabled" type="checkbox" role="switch"></label>
            <div class="form-grid">
              <label>Pause when
                <select v-model="settings.ingestion_pause.combine"><option value="any">Any condition matches</option><option value="all">All conditions match</option></select>
              </label>
              <label>Pause after matching samples<input v-model.number="settings.ingestion_pause.pause_after_samples" type="number" min="1" max="100"></label>
              <label>Resume after clear samples<input v-model.number="settings.ingestion_pause.resume_after_samples" type="number" min="1" max="100"></label>
            </div>
            <label class="switch inline-toggle"><span>Pause when controller cannot be reached</span><input v-model="settings.ingestion_pause.pause_on_controller_unreachable" type="checkbox" role="switch"></label>
            <div v-for="(condition, index) in settings.ingestion_pause.conditions" :key="index" class="ingestion-condition card">
              <div class="form-grid">
                <label>Register
                  <select v-model="condition.register_key">
                    <option v-for="register in settings.ingestion_pause_registers" :key="register.key" :value="register.key">{{ register.label }} ({{ register.key }}){{ register.unit ? ` · ${register.unit}` : '' }}</option>
                  </select>
                </label>
                <label>Condition
                  <select v-model="condition.operator">
                    <option value="invalid">Reading is invalid</option>
                    <option value="above">Value is above</option>
                    <option value="at_or_above">Value is at or above</option>
                    <option value="below">Value is below</option>
                    <option value="at_or_below">Value is at or below</option>
                    <option value="equals">Value equals</option>
                    <option value="raw_equals">Raw register equals</option>
                  </select>
                </label>
                <label v-if="condition.operator !== 'invalid'">Threshold<input v-model.number="condition.value" type="number" step="any"></label>
              </div>
              <button type="button" class="secondary-action" :disabled="settings.ingestion_pause.conditions.length <= 1" @click="removeIngestionCondition(index)">Remove condition</button>
            </div>
            <div class="toolbar">
              <button type="button" class="secondary-action" @click="addIngestionCondition">Add condition</button>
              <button :disabled="settingsLoading" @click="saveIngestionPausePolicy">{{ settingsLoading ? 'Saving...' : 'Save pause rules' }}</button>
            </div>
          </div>
          <div class="card">
            <h2>Current ingestion state</h2>
            <div class="kv">
              <div><small>Routine ingestion</small><strong>{{ snapshot.ingestion?.paused ? 'Paused' : 'Active' }}</strong></div>
              <div><small>Reason</small><strong>{{ snapshot.ingestion?.reason || 'No pause condition active' }}</strong></div>
            </div>
            <p class="muted">A pressure limit is an operational assumption, not a verified Sullair trip point. Use a few known on/off cycles to tune the selected register and thresholds.</p>
          </div>
        </div>

        <div v-else-if="settingsSection === 'display'" class="settings-grid">
          <div class="card">
            <h2>Display preferences</h2><p class="muted">Saved in this browser; they do not change controller values.</p>
            <div class="form-grid">
              <label>Units<select v-model="displaySettings.unitSystem"><option value="imperial">Imperial</option><option value="metric">Metric</option></select></label>
              <label>Temperature<select v-model="displaySettings.temperatureUnit"><option value="F">Fahrenheit (F)</option><option value="C">Celsius (C)</option></select></label>
              <label>Time zone<select v-model="displaySettings.timeZone"><optgroup v-for="group in timeZoneGroups" :key="group.region" :label="group.region"><option v-for="zone in group.zones" :key="zone" :value="zone">{{ zone }}</option></optgroup></select></label>
              <label>Time format<select v-model="displaySettings.timeFormat"><option value="12h">12-hour (AM/PM)</option><option value="24h">24-hour</option></select></label>
              <label>Decimal precision<input v-model.number="displaySettings.precision" type="number" min="0" max="4"></label>
              <label>Stale-data threshold (seconds)<input v-model.number="displaySettings.staleSeconds" type="number" min="5" max="300"></label>
              <label>Startup page<select v-model="displaySettings.startupView"><option v-for="item in views" :key="item" :value="item">{{ pageInfo[item][0] }}</option></select></label>
            </div>
            <button @click="saveDisplaySettings">Save display preferences</button>
          </div>
        </div>

        <div v-else-if="settingsSection === 'alarms'" class="settings-grid">
          <div class="card">
            <h2>Alarm presentation</h2><p class="muted">Alarm conditions come from controller fault/status registers and collection quality. Their meaning is not user-configurable. Communication-only status stays in the page header; this preference controls the persistent fault and warning banner.</p>
            <label class="switch inline-toggle"><span>Show fault and warning banner</span><input type="checkbox" role="switch" v-model="alarmSettings.bannerEnabled"></label>
            <button @click="saveAlarmSettings">Save alarm preferences</button>
          </div>
        </div>
        <div v-else-if="settingsSection === 'delivery'" class="delivery-settings-page">
          <DeliverySettings :delivery="delivery" @saved="delivery = $event" />
          <div class="settings-grid">
            <div class="card">
              <h2>Export status</h2>
              <div class="section-head"><span class="pill" :class="deliveryState.className">{{ deliveryState.label }}</span></div>
              <p class="muted">Remote export sends completed telemetry and never changes controller values.</p>
              <div class="kv">
                <div><small>Endpoint</small><strong>{{ delivery.url || 'Not configured' }}</strong></div>
                <div><small>Authentication</small><strong>{{ delivery.auth_mode || 'none' }}</strong></div>
                <div><small>Credentials</small><strong>{{ delivery.credentials_configured ? 'Configured' : 'Not configured' }}</strong></div>
                <div><small>Payload schema</small><strong>{{ delivery.payload_schema || '-' }}</strong></div>
                <div><small>Batch size</small><strong>{{ delivery.batch_size || '-' }}</strong></div>
                <div><small>TLS verification</small><strong>{{ delivery.verify_tls ? 'Enabled' : 'Disabled' }}</strong></div>
              </div>
            </div>
            <div class="card">
              <h2>Queue health</h2>
              <p class="muted">Completed local polls are queued before export. A temporary Wi-Fi or API outage does not discard queued data.</p>
              <div class="kv">
                <div><small>Queued total</small><strong>{{ delivery.queue?.total || 0 }}</strong></div>
                <div><small>Pending</small><strong>{{ delivery.queue?.pending || 0 }}</strong></div>
                <div><small>Failed</small><strong>{{ delivery.queue?.failed || 0 }}</strong></div>
                <div><small>Acknowledged</small><strong>{{ delivery.queue?.acknowledged || 0 }}</strong></div>
                <div><small>Last successful export</small><strong>{{ delivery.last_success_at_utc ? formatTimestamp(delivery.last_success_at_utc) : 'None' }}</strong></div>
                <div><small>Worker</small><strong>{{ delivery.worker_running ? 'Running' : 'Stopped' }}</strong></div>
              </div>
              <div v-if="delivery.backlog_state === 'growing' || delivery.backlog_state === 'warning'" class="queue-warning" role="status">Backlog warning: {{ (delivery.queue?.pending || 0) + (delivery.queue?.failed || 0) }} events waiting. Failed events retry with bounded backoff, up to one hour.</div>
              <div v-else-if="delivery.backlog_state === 'recovering'" class="queue-recovery" role="status">Backlog is recovering. The warning clears when the queue reaches {{ delivery.backlog_recovery_threshold }} or fewer events.</div>
              <div v-else class="queue-recovery" role="status">Queue is below the backlog warning threshold of {{ delivery.backlog_warning_threshold }} waiting events.</div>
              <div v-if="delivery.last_error" class="notice">{{ delivery.last_error }}</div>
            </div>
          </div>
        </div>
        <div v-else-if="settingsSection === 'updates'" class="settings-grid software-update-grid">
          <div class="card">
          <div class="section-head">
            <div><div class="eyebrow">Pi maintenance</div><h2>Software update</h2></div>
            <span class="pill" :class="updateStatus.state === 'error' ? 'alarm' : updateStatus.state === 'up_to_date' || updateStatus.state === 'complete' ? 'ok' : 'offline'">{{ updateBusy ? 'In progress' : updateStatus.state === 'error' ? 'Needs attention' : updateStatus.state === 'available' ? 'Update available' : updateStatus.state === 'up_to_date' || updateStatus.state === 'complete' ? 'Up to date' : 'Not checked' }}</span>
          </div>
          <p class="muted">Check GitHub’s main branch to compare versions. Installing an update restarts SullairLink and briefly pauses monitoring; it does not write to the compressor.</p>
          <p v-if="updateStatus.supported" class="muted">The Pi checks for updates automatically every {{ updateStatus.check_interval_minutes || 15 }} minutes. Installation is manual unless you enable automatic installation below.</p>
          <p v-if="updateStatus.last_checked_at" class="muted">Last successful check: {{ formatCommitDate(updateStatus.last_checked_at) }}</p>
          <div v-if="updateStatus.supported" class="form-grid update-interval">
            <label>Check for updates every (minutes)<input v-model.number="checkIntervalInput" type="number" min="1" max="1440" step="1" :disabled="checkIntervalSaving" @input="checkIntervalDirty = true"></label>
            <button :disabled="!checkIntervalDirty || checkIntervalSaving" @click="saveCheckInterval">{{ checkIntervalSaving ? 'Saving…' : 'Save interval' }}</button>
          </div>
          <div class="version-grid">
            <div class="version-panel">
              <h3>Installed version</h3>
              <strong>{{ updateStatus.installed_version?.commit || 'Version unavailable' }}</strong>
              <p>{{ updateStatus.installed_version?.title || 'Could not read the local Git commit.' }}</p>
              <small>{{ updateStatus.installed_version?.installed_at ? `Installed on ${formatCommitDate(updateStatus.installed_version.installed_at)}` : 'Install date not recorded for this version.' }}</small>
              <small v-if="updateStatus.installed_version?.date">Commit created {{ formatCommitDate(updateStatus.installed_version.date) }}</small>
              <p v-if="updateStatus.working_tree_dirty" class="notice">This checkout has local changes in addition to the commit shown.</p>
            </div>
            <div v-if="updateStatus.available_version" class="version-panel">
              <h3>Latest on GitHub</h3>
              <strong>{{ updateStatus.available_version.commit }}</strong>
              <p>{{ updateStatus.available_version.title }}</p>
              <small>Committed {{ formatCommitDate(updateStatus.available_version.date) }}</small>
            </div>
          </div>
          <label v-if="updateStatus.supported" class="switch">
            <span>Automatically install updates found by a check</span>
            <input type="checkbox" :checked="!!updateStatus.auto_install_enabled" :disabled="autoInstallSaving" @change="handleAutoInstallChange">
          </label>
          <p v-if="updateStatus.supported" class="muted">Automatic installation downloads the update, installs it, and restarts SullairLink. Live monitoring pauses briefly during the restart.</p>
          <p v-if="updatePreferenceMessage" class="notice" role="status">{{ updatePreferenceMessage }}</p>
          <p v-if="!updateStatus.supported" class="notice" role="status">{{ updateStatus.reason || 'Updates are not available in this dashboard session.' }}</p>
          <button :disabled="!updateStatus.supported || updateBusy" @click="updateStatus.state === 'available' ? installSoftwareUpdate() : checkForUpdates()">{{ updateBusy ? (updateStatus.stage || 'Working…') : updateStatus.state === 'available' ? 'Install this update' : 'Check for updates' }}</button>
          <p v-if="updateStatus.message" class="notice" role="status" aria-live="polite">{{ updateStatus.message }}</p>
          <pre v-if="updateStatus.detail" class="update-detail">{{ updateStatus.detail }}</pre>
          </div>
        </div>
        <div v-if="settingsMessage" class="notice" role="status">{{ settingsMessage }}</div>
      </section>

    </main>
  </div>
  <div v-if="selected" class="modal-back" @click.self="closeModal">
    <div class="modal">
      <div class="modal-head">
        <div class="modal-title">
          <input
            v-if="displayNameEditing"
            id="register-display-name"
            v-model="displayNameInput"
            class="modal-name-field"
            type="text"
            maxlength="120"
            :disabled="displayNameSaving"
            :placeholder="selected.description || selected.key"
            aria-label="Display name"
            @keydown.enter.prevent="saveDisplayName"
            @keydown.esc.stop.prevent="cancelDisplayNameEdit"
            autofocus
          >
          <h2 v-else>{{ registerDisplayName(selected) }}</h2>
          <div v-if="displayNameEditing" class="display-name-hint">Blank restores the catalog or pilot name.</div>
          <p v-if="displayNameMessage" class="display-name-status" role="status" aria-live="polite">{{ displayNameMessage }}</p>
        </div>
        <div class="modal-head-actions">
          <template v-if="displayNameEditing">
            <button type="button" @click="cancelDisplayNameEdit" :disabled="displayNameSaving">Cancel</button>
            <button type="button" @click="saveDisplayName" :disabled="displayNameSaving">{{ displayNameSaving ? 'Saving...' : 'Save' }}</button>
          </template>
          <button v-else type="button" class="edit-display-name" @click="beginDisplayNameEdit">Edit</button>
          <button type="button" class="close" aria-label="Close register definition" @click="closeModal"><X :size="18" :stroke-width="2" aria-hidden="true" /></button>
        </div>
      </div>
      <div class="modal-content">
        <section v-if="selected.collection_eligible && registerCollectionPolicy" class="register-collection-settings">
          <header class="collection-policy-heading">
            <div>
              <h3>Collection settings</h3>
              <p>Choose when to read this register and when to keep its readings.</p>
            </div>
            <span class="collection-policy-point">{{ registerDisplayName(selected) }}</span>
          </header>

          <label class="collection-enabled-row">
            <span class="switch"><input v-model="registerCollectionPolicy.enabled" type="checkbox" role="switch" :aria-label="`Collect ${registerDisplayName(selected)}`"></span>
            <span class="collection-enabled-copy">
              <strong>Collect this register</strong>
              <small>{{ registerCollectionPolicy.enabled ? 'This register is included in polling.' : 'This register is currently excluded from polling.' }}</small>
            </span>
          </label>

          <div v-if="registerCollectionPolicy.enabled" class="collection-policy-body">
            <fieldset class="collection-policy-group">
              <legend><span class="collection-step">1</span> Poll frequency</legend>
              <p class="collection-group-help">How often should the device read this register?</p>
              <div class="collection-choice-grid collection-poll-choices">
                <label class="collection-choice" :class="{ selected: registerCollectionPolicy.use_baseline }">
                  <input v-model="registerCollectionPolicy.use_baseline" type="radio" name="register-poll-mode" :value="true">
                  <span><strong>Use baseline</strong><small>Every {{ settings.collection.fast_interval_seconds || 30 }} seconds</small></span>
                </label>
                <label class="collection-choice" :class="{ selected: !registerCollectionPolicy.use_baseline }">
                  <input v-model="registerCollectionPolicy.use_baseline" type="radio" name="register-poll-mode" :value="false">
                  <span><strong>Custom interval</strong><small>Set a schedule for this register</small></span>
                </label>
              </div>
              <label v-if="!registerCollectionPolicy.use_baseline" class="collection-value-field">
                <span>Read every</span>
                <span class="collection-input-unit"><input v-model.number="registerCollectionPolicy.poll_interval_seconds" type="number" min="1" max="3600" aria-label="Poll interval in seconds"><span>seconds</span></span>
              </label>
            </fieldset>

            <fieldset class="collection-policy-group">
              <legend><span class="collection-step">2</span> Save readings</legend>
              <p class="collection-group-help">Choose which readings are added to local history and sent for export.</p>
              <div class="collection-choice-grid collection-save-choices">
                <label class="collection-choice" :class="{ selected: registerCollectionPolicy.save_mode === 'timer' }">
                  <input v-model="registerCollectionPolicy.save_mode" type="radio" name="register-save-mode" value="timer">
                  <span><strong>On a schedule</strong><small>Keep a reading periodically</small></span>
                </label>
                <label class="collection-choice" :class="{ selected: registerCollectionPolicy.save_mode === 'change' }">
                  <input v-model="registerCollectionPolicy.save_mode" type="radio" name="register-save-mode" value="change">
                  <span><strong>When it changes</strong><small>Keep readings when the value changes</small></span>
                </label>
                <label v-if="selected.decoder !== 'ascii_text' && selected.decoder !== 'sullair_part_number'" class="collection-choice" :class="{ selected: registerCollectionPolicy.save_mode === 'trigger' }">
                  <input v-model="registerCollectionPolicy.save_mode" type="radio" name="register-save-mode" value="trigger">
                  <span><strong>When a condition is met</strong><small>Keep readings when a trigger is entered or cleared</small></span>
                </label>
              </div>

              <label v-if="registerCollectionPolicy.save_mode === 'timer'" class="collection-value-field">
                <span>Save every <small>Leave blank to save each time this register is read.</small></span>
                <span class="collection-input-unit"><input v-model.number="registerCollectionPolicy.save_interval_seconds" type="number" min="1" max="86400" placeholder="Same as poll interval" aria-label="Save interval in seconds"><span>seconds</span></span>
              </label>
              <label v-if="registerCollectionPolicy.save_mode === 'change' && !discreteCollectionDecoders.has(selected.decoder || '') && selected.decoder !== 'ascii_text' && selected.decoder !== 'sullair_part_number'" class="collection-value-field">
                <span>Minimum change to save <small>Compared with the last saved reading ({{ selected.unit || 'register units' }}).</small></span>
                <span class="collection-input-unit"><input v-model.number="registerCollectionPolicy.change_threshold" type="number" min="0" step="any" aria-label="Minimum numeric change"><span>{{ selected.unit || 'units' }}</span></span>
              </label>
              <p v-else-if="registerCollectionPolicy.save_mode === 'change'" class="collection-rule-note">A reading is saved when its decoded state differs from the last saved state.</p>
              <div v-if="registerCollectionPolicy.save_mode === 'trigger'" class="collection-trigger-fields">
                <label><span>Trigger condition</span><select v-model="registerCollectionPolicy.trigger_operator"><option v-if="!discreteCollectionDecoders.has(selected.decoder || '')" value="above">Value is above</option><option v-if="!discreteCollectionDecoders.has(selected.decoder || '')" value="below">Value is below</option><option value="equals">Value equals</option></select></label>
                <label><span>Trigger value <small>{{ selected.unit || 'register value' }}</small></span><input v-model.number="registerCollectionPolicy.trigger_value" type="number" step="any"></label>
              </div>
            </fieldset>
            <p class="collection-safety-note">Enable only registers supported by this controller. The first valid reading is always saved; short intervals increase controller traffic and local storage use.</p>
          </div>

          <footer class="collection-policy-footer">
            <p v-if="registerCollectionMessage" :class="['collection-policy-status', { error: registerCollectionMessage !== 'Collection policy saved on this device.' }]" role="status" aria-live="polite">{{ registerCollectionMessage }}</p>
            <button type="button" class="collection-save-button" :disabled="registerCollectionSaving" @click="saveRegisterCollectionPolicy">{{ registerCollectionSaving ? 'Saving settings…' : 'Save settings' }}</button>
          </footer>
        </section>
        <div class="kv modal-grid">
          <div><small>Catalog description</small><strong>{{ selected.description || selected.key }}</strong></div>
          <div v-for="item in [['Register key',selected.key],['Documented address',selected.documented_address ?? selected.address],['Wire address',selected.wire_address],['Number of 16-bit words',selected.width],['Modbus function',modbusFunctionDisplay(selected)],['Category',selected.category],['Metric',selected.metric],['Unit',selected.unit],['Scale',selected.scale],['Raw type',selected.raw_type],['Access',selected.access],['Status',selected.implementation_status]]" :key="item[0]"><small>{{ item[0] }}</small><strong>{{ item[1] ?? '—' }}</strong></div>
          <div v-if="selected.minimum != null || selected.default != null || selected.maximum != null">
            <small>Documented raw limits</small>
            <strong>Min {{ selected.minimum ?? '—' }} · Default {{ selected.default ?? '—' }} · Max {{ selected.maximum ?? '—' }}</strong>
          </div>
        </div>
        <!-- Compact enums open by default; longer state lists stay collapsed. -->
        <details v-if="selected.value_labels?.length" class="register-value-labels" :open="['language', 'mode_set', 'pressure_units', 'temperature_units'].includes(selected.decoder || '')">
          <summary>Value definitions ({{ selected.value_labels.length }})</summary>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Raw value</th><th>Meaning</th><th>Source / verification</th></tr></thead>
              <tbody>
                <tr v-for="valueLabel in selected.value_labels" :key="valueLabel.raw_value">
                  <td>{{ valueLabel.raw_value }}</td>
                  <td>{{ valueLabel.label }}</td>
                  <td>{{ valueLabel.source_document || 'Unspecified' }}<small v-if="valueLabel.source_page"> · {{ valueLabel.source_page }}</small><small v-if="valueLabel.model_scope"> · {{ valueLabel.model_scope }}</small><small> · {{ valueLabel.verified ? 'Verified' : 'Not independently verified' }}</small></td>
                </tr>
              </tbody>
            </table>
          </div>
        </details>
        <details v-if="selected.bit_labels?.length" class="register-bit-labels" :open="selected.category === 'warnings'">
          <summary>Warning bit definitions ({{ selected.bit_labels.length }})</summary>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Bit index</th><th>Warning number</th><th>Meaning</th><th>Source</th></tr></thead>
              <tbody>
                <tr v-for="bitLabel in selected.bit_labels" :key="bitLabel.bit_index">
                  <td>{{ bitLabel.bit_index }}</td>
                  <td>{{ bitLabel.warning_number }}</td>
                  <td>{{ bitLabel.label }}</td>
                  <td>{{ bitLabel.source_document || 'Unspecified' }}<small v-if="bitLabel.source_page"> · {{ bitLabel.source_page }}</small><small v-if="bitLabel.model_scope"> · {{ bitLabel.model_scope }}</small><small> · {{ bitLabel.verified ? 'Verified' : 'Not independently verified' }}</small></td>
                </tr>
              </tbody>
            </table>
          </div>
        </details>
        <div class="live">
          <div class="eyebrow">Live data preview</div>
          <strong v-if="selected.category === 'warnings'">{{ previewLoading ? 'Reading...' : livePreview?.error ? 'Warning data unavailable' : livePreview?.raw == null ? 'No warning data received' : popupActiveWarnings.length ? `${popupActiveWarnings.length} active warning${popupActiveWarnings.length === 1 ? '' : 's'}` : 'No active warning bits' }}</strong>
          <strong v-else-if="previewLoading">Reading...</strong>
          <strong v-else>{{ livePreview?.value ?? '—' }} {{ livePreview?.unit || '' }}</strong>
          <ul v-if="selected.category === 'warnings' && popupActiveWarnings.length" class="active-warning-list">
            <li v-for="warning in popupActiveWarnings" :key="`${warning.groupTag}:${warning.bitIndex}`">Warning {{ warning.warningNumber }} ({{ warning.groupTag }} bit {{ warning.bitIndex }}): {{ warning.label }}</li>
          </ul>
          <div class="muted">Raw: {{ JSON.stringify(livePreview?.raw) || '—' }}</div>
          <div v-if="livePreview?.error" class="notice">{{ livePreview.error }}</div>
          <button type="button" @click="refreshRegisterPreview(selected!)">Refresh live value</button>
        </div>
        <p class="notice">{{ selected.notes || 'Verify provisional mappings against the HMI before relying on this value.' }}</p>
      </div>
    </div>
  </div>
</template>
