<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, type Catalog, type DeliveryStatus, type Observation, type RegisterDefinition, type Snapshot, type SoftwareUpdateStatus } from './api'
import OperatorTerminology from './components/OperatorTerminology.vue'
import DeliverySettings from './components/DeliverySettings.vue'

const TrendChart = defineAsyncComponent(() => import('./components/TrendChart.vue'))

type View = 'overview' | 'alarms' | 'trends' | 'registers' | 'diagnostics' | 'identity' | 'settings' | 'updates'
type SettingsSection = 'equipment' | 'collection' | 'display' | 'alarms' | 'terminology' | 'delivery'
const views: View[] = ['overview', 'alarms', 'trends', 'registers', 'diagnostics', 'identity', 'settings', 'updates']
const settingsSections: { key: SettingsSection; label: string }[] = [
  { key: 'equipment', label: 'Equipment' },
  { key: 'collection', label: 'Collection' },
  { key: 'display', label: 'Display' },
  { key: 'alarms', label: 'Alarms' },
  { key: 'terminology', label: 'Terminology' },
  { key: 'delivery', label: 'Data delivery' },
]
const initialHash = location.hash.slice(1)
const view = ref<View>(initialHash === 'delivery' ? 'settings' : views.includes(initialHash as View) ? initialHash as View : 'overview')
const snapshot = ref<Snapshot>({})
const catalog = ref<Catalog>({ registers: [] })
const diagnostics = ref<Record<string, any>>({})
const delivery = ref<DeliveryStatus>({})
const updateStatus = ref<SoftwareUpdateStatus>({ state: 'idle' })
const autoInstallSaving = ref(false)
const updatePreferenceMessage = ref('')
const checkIntervalInput = ref(15)
const checkIntervalDirty = ref(false)
const checkIntervalSaving = ref(false)
const history = ref<Observation[]>([])
const historyCounts = ref<Record<string, number>>({})
const historyError = ref('')
const selected = ref<RegisterDefinition | null>(null)
const livePreview = ref<Record<string, any> | null>(null)
const search = ref('')
const category = ref('')
const scope = ref('all')
const page = ref(1)
const pageSize = 50
const loading = ref(false)
const previewLoading = ref(false)
const dataError = ref('')
const settings = ref<Record<string, any>>({ collection: {}, connection: {}, database: {}, limits: {} })
const settingsLoading = ref(false)
const settingsMessage = ref('')
const settingsSection = ref<SettingsSection>(initialHash === 'delivery' ? 'delivery' : 'equipment')
const identityForm = ref({ name: '', model: '', serial_number: '' })
const displaySettings = ref({ unitSystem: 'imperial', temperatureUnit: 'F', timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone, precision: 2, staleSeconds: 15, startupView: 'overview' })
const alarmSettings = ref({ communicationDelaySeconds: 10, bannerEnabled: true })
const operatorLabels = ref<Record<string, string>>({
  discharge: 'Package pressure', sump: 'Sump pressure', oil: 'Oil pressure', network: 'Network pressure',
  temperature: 'Discharge temperature', power: 'Package power', current: 'Package current',
  delivery: 'Delivery percentage', airflow: 'Air delivery', state: 'Operating state', mode: 'Operating mode',
})
let liveTimer: number | undefined
let liveRequestActive = false
const LIVE_REFRESH_MS = 5000
let metadataLoaded = false
let refreshActive = false
let updatePollTimer: number | undefined
let updateStatusRefreshTimer: number | undefined
let reloadAfterUpdate = false

const updateBusy = computed(() => ['checking', 'updating', 'restarting'].includes(updateStatus.value.state || ''))

const pageInfo: Record<View, [string, string]> = {
  overview: ['Overview', 'Live operating condition and recent activity'],
  alarms: ['Alarm summary', 'Active abnormal conditions and communication status'],
  trends: ['Trends', 'Recorded SQLite history for selected metrics'],
  registers: ['Register explorer', 'Catalog reference and pilot tracking scope'],
  diagnostics: ['Diagnostics', 'Collector, database, and connection health'],
  identity: ['Identity', 'Configured compressor and applicable controller profile'],
  settings: ['Settings', 'Equipment, collection, display, alarms, terminology, and data delivery'],
  updates: ['Software update', 'Update SullairLink on this Pi'],
}
const title = computed(() => pageInfo[view.value][0])
const subtitle = computed(() => pageInfo[view.value][1])
const connected = computed(() => !!snapshot.value.connected)
const contextPoints = computed(() => catalog.value.registers.filter((item) => item.pilot_display_group === 'context'))
const faultPoint = computed(() => contextPoints.value.find((item) => item.pilot_dashboard_key === 'fault'))
const faultValue = computed(() => snapshot.value.values?.[faultPoint.value?.pilot_dashboard_key || 'fault']?.value)
const faultActive = computed(() => faultValue.value !== undefined && faultValue.value !== null && Number(faultValue.value) !== 0)
const faultLabel = computed(() => faultActive.value ? `Fault code ${faultValue.value}` : 'No active fault')
const alarmItems = computed(() => [
  ...(!connected.value ? [{ severity: 'warning', title: 'Communication unavailable', detail: 'No live values can be confirmed from the controller.' }] : []),
  ...(faultActive.value ? [{ severity: 'critical', title: 'Active controller fault', detail: `Fault code ${snapshot.value.values?.fault?.value}` }] : []),
])
const categories = computed(() => [...new Set(catalog.value.registers.map((x) => x.category).filter(Boolean))].sort())
const filteredRegisters = computed(() => catalog.value.registers.filter((item) => {
  const haystack = JSON.stringify(item).toLowerCase()
  return (!search.value || haystack.includes(search.value.toLowerCase())) &&
    (!category.value || item.category === category.value) &&
    (scope.value !== 'pilot' || !!item.pilot_tracking)
}))
const pageCount = computed(() => Math.max(1, Math.ceil(filteredRegisters.value.length / pageSize)))
const pilotTrackedCount = computed(() => catalog.value.registers.filter((item) => !!item.pilot_tracking).length)
const pagedRegisters = computed(() => {
  const start = (page.value - 1) * pageSize
  return filteredRegisters.value.slice(start, start + pageSize)
})
const trendDefinitions = computed(() => catalog.value.registers.filter((x) => (x.unit || x.metric) && (historyCounts.value[x.key] || 0) > 0))
const trendKey = ref('')
const trendDefinition = computed(() => trendDefinitions.value.find((x) => x.key === trendKey.value))
const identityRegisters = computed(() => catalog.value.registers.filter((x) => x.category === 'sts_controller_identity'))
const otherProfileIdentityRegisters = computed(() => catalog.value.registers.filter((x) => x.category === 'ws_controller_identity'))
const liveMetrics = computed(() => catalog.value.registers.filter((item) => item.pilot_display_group === 'metric'))
const operationCounters = computed(() => catalog.value.registers.filter((item) => item.pilot_display_group === 'counter'))
const deliveryState = computed(() => {
  if (!delivery.value.enabled) return { label: 'Disabled', className: 'offline' }
  if (delivery.value.state === 'misconfigured') return { label: 'Needs configuration', className: 'alarm' }
  if (delivery.value.state === 'error') return { label: 'Attention required', className: 'alarm' }
  if (delivery.value.backlog_state === 'growing' || delivery.value.backlog_state === 'warning') return { label: 'Queue backlog', className: 'offline' }
  return { label: 'Ready', className: 'ok' }
})

function setView(next: View) {
  view.value = next
  location.hash = next
  if (next === 'trends' && !history.value.length) loadHistory()
  if (next === 'updates') {
    loadUpdateStatus()
    startUpdateStatusRefresh()
  } else {
    stopUpdateStatusRefresh()
  }
}
function openSettingsSection(section: SettingsSection) {
  settingsSection.value = section
  setView('settings')
}
function formatTimestamp(value: unknown) {
  if (typeof value !== 'string' || !value) return value ?? '—'
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return value
  const options: Intl.DateTimeFormatOptions = {
    year: 'numeric', month: 'short', day: 'numeric',
    hour: 'numeric', minute: '2-digit', second: '2-digit', timeZoneName: 'short',
  }
  try {
    return new Intl.DateTimeFormat('en-US', { ...options, timeZone: displaySettings.value.timeZone }).format(date)
  } catch {
    return new Intl.DateTimeFormat('en-US', options).format(date)
  }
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
function value(key: string, fallback = '—') {
  const item = snapshot.value.values?.[key]
  if (!item) return fallback
  if (key === 'state' || key === 'mode') return item.decoded?.label ?? item.value ?? fallback
  if (key === 'discharge_temperature' || ['degf', 'degc'].includes(item.unit?.toLowerCase() || '')) return formatTemperature(item.value, item.unit)
  const formatted = formatNumber(item.value)
  return item.unit ? `${formatted} ${item.unit}` : formatted
}
function contextValue(item: RegisterDefinition) {
  return item.pilot_dashboard_key === 'fault' ? faultLabel.value : value(item.pilot_dashboard_key || item.key)
}
function label(key: string, fallback: string) { return operatorLabels.value[key] || fallback }
function trackingCadence(item: RegisterDefinition) {
  if (item.pilot_tracking === 'process_status') return `Process/status · ${settings.value.collection.fast_interval_seconds || 30} s`
  if (item.pilot_tracking === 'counter') return `Counter · ${Math.round((settings.value.collection.counter_interval_seconds || 300) / 60)} min`
  return 'Not in pilot feed'
}
function counter(key: string) {
  const item = snapshot.value.counters?.[key]
  if (!item) return '—'
  if (typeof item.raw === 'number' && Number.isFinite(item.raw)) {
    return item.raw >= 60 ? `${(item.raw / 60).toFixed(1)} h` : `${item.raw} min`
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
    const diagnosticsPromise = api<Record<string, any>>('/api/diagnostics')
    const deliveryPromise = api<DeliveryStatus>('/api/delivery')
    snapshot.value = await snapshotPromise
    diagnostics.value = await diagnosticsPromise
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
  } catch (error) { dataError.value = String(error) } finally { loading.value = false; refreshActive = false }
}
async function loadUpdateStatus() {
  try {
    updateStatus.value = await api<SoftwareUpdateStatus>('/api/update')
    if (!checkIntervalDirty.value) checkIntervalInput.value = updateStatus.value.check_interval_minutes || 15
    if (updateBusy.value) startUpdatePolling()
  } catch (error) {
    updateStatus.value = { state: 'error', supported: false, message: String(error) }
  }
}
async function saveCheckInterval() {
  const minutes = checkIntervalInput.value
  if (!Number.isInteger(minutes) || minutes < 1 || minutes > 1440) {
    updatePreferenceMessage.value = 'Enter a whole number from 1 to 1440 minutes.'
    return
  }
  checkIntervalSaving.value = true
  updatePreferenceMessage.value = ''
  try {
    updateStatus.value = await api<SoftwareUpdateStatus>('/api/update', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ check_interval_minutes: minutes }),
    })
    checkIntervalInput.value = updateStatus.value.check_interval_minutes || minutes
    checkIntervalDirty.value = false
    updatePreferenceMessage.value = `Update check interval saved: every ${checkIntervalInput.value} minute${checkIntervalInput.value === 1 ? '' : 's'}.`
  } catch (error) {
    updatePreferenceMessage.value = `Could not save update interval: ${String(error)}`
  } finally {
    checkIntervalSaving.value = false
  }
}
function startUpdateStatusRefresh() {
  if (updateStatusRefreshTimer !== undefined) return
  updateStatusRefreshTimer = window.setInterval(() => {
    if (view.value === 'updates' && !updateBusy.value) void loadUpdateStatus()
  }, 60_000)
}
function stopUpdateStatusRefresh() {
  if (updateStatusRefreshTimer !== undefined) window.clearInterval(updateStatusRefreshTimer)
  updateStatusRefreshTimer = undefined
}
function startUpdatePolling() {
  if (updatePollTimer !== undefined) return
  updatePollTimer = window.setInterval(async () => {
    try {
      updateStatus.value = await api<SoftwareUpdateStatus>('/api/update')
      if (reloadAfterUpdate && updateStatus.value.state === 'complete') {
        reloadAfterUpdate = false
        window.setTimeout(() => window.location.reload(), 500)
        return
      }
      if (reloadAfterUpdate && updateStatus.value.state === 'error') reloadAfterUpdate = false
      if (!updateBusy.value && updatePollTimer !== undefined) {
        window.clearInterval(updatePollTimer)
        updatePollTimer = undefined
      }
    } catch {
      // Keep the last progress message visible while systemd restarts the service.
    }
  }, 1500)
}
async function requestSoftwareUpdate(action: 'check' | 'install') {
  updateStatus.value = { ...updateStatus.value, state: action === 'check' ? 'checking' : 'updating', message: action === 'check' ? 'Checking GitHub for updates…' : 'Preparing installation…', detail: '' }
  try {
    updateStatus.value = await api<SoftwareUpdateStatus>('/api/update', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action }),
    })
    reloadAfterUpdate = action === 'install' && ['updating', 'restarting'].includes(updateStatus.value.state || '')
    if (updateBusy.value) startUpdatePolling()
  } catch (error) {
    updateStatus.value = { ...updateStatus.value, state: 'error', message: action === 'check' ? 'Could not check for updates.' : 'Could not start update.', detail: String(error) }
  }
}
function checkForUpdates() { return requestSoftwareUpdate('check') }
function installSoftwareUpdate() {
  if (!window.confirm('Install this version and restart SullairLink? Live monitoring will pause briefly. This update does not write to the compressor.')) return
  return requestSoftwareUpdate('install')
}
async function handleAutoInstallChange(event: Event) {
  const input = event.target as HTMLInputElement
  const enabled = input.checked
  if (enabled && !window.confirm('Enable automatic installation? When a check finds an update, SullairLink will install it and restart. Live monitoring will pause briefly. No commands will be sent to the compressor.')) {
    input.checked = !!updateStatus.value.auto_install_enabled
    return
  }
  autoInstallSaving.value = true
  updatePreferenceMessage.value = ''
  try {
    updateStatus.value = await api<SoftwareUpdateStatus>('/api/update', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ auto_install_enabled: enabled }),
    })
    updatePreferenceMessage.value = enabled ? 'Automatic installation is enabled.' : 'Automatic installation is disabled.'
  } catch (error) {
    updatePreferenceMessage.value = `Could not save automatic installation preference: ${String(error)}`
  } finally {
    autoInstallSaving.value = false
  }
}
function formatCommitDate(value?: string) {
  if (!value) return 'Date unavailable'
  return formatTimestamp(value)
}
async function refreshLiveSnapshot() {
  if (liveRequestActive) return
  liveRequestActive = true
  try {
    const [nextSnapshot, nextDelivery] = await Promise.all([
      api<Snapshot>('/api/read'),
      api<DeliveryStatus>('/api/delivery'),
    ])
    snapshot.value = nextSnapshot
    delivery.value = nextDelivery
  } catch (error) {
    // Keep the last values visible during a transient poll failure. The next
    // successful snapshot will update the connection status and timestamp.
    if (!snapshot.value.time) dataError.value = String(error)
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
function saveDisplaySettings() { localStorage.setItem('sullairlink.display', JSON.stringify(displaySettings.value)); settingsMessage.value = 'Display preferences saved on this browser.' }
function saveAlarmSettings() { localStorage.setItem('sullairlink.alarm', JSON.stringify(alarmSettings.value)); settingsMessage.value = 'Alarm presentation preferences saved on this browser.' }
function applyOperatorLabels(labels: Record<string, string>) { operatorLabels.value = labels }
async function saveOperatorLabels() {
  try {
    const result = await api<{ labels: Record<string, string> }>('/api/operator-labels', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ labels: operatorLabels.value }) })
    operatorLabels.value = { ...operatorLabels.value, ...result.labels }
    settingsMessage.value = 'Operator terminology saved to SQLite.'
  } catch (error) { settingsMessage.value = String(error) }
}
async function loadHistory() {
  if (!trendKey.value) return
  try { const result = await api<{ observations: Observation[]; error?: string }>(`/api/history?key=${encodeURIComponent(trendKey.value)}`); history.value = result.observations || []; historyError.value = result.error || '' }
  catch (error) { history.value = []; historyError.value = String(error) }
}
async function toggleLogging(enabled: boolean) { snapshot.value = await api<Snapshot>('/api/logging', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled }) }) }
async function openRegister(item: RegisterDefinition) { selected.value = item; livePreview.value = null; previewLoading.value = true; try { livePreview.value = await api<Record<string, any>>(`/api/register-preview?key=${encodeURIComponent(item.key)}`) } finally { previewLoading.value = false } }
function closeModal() { selected.value = null; livePreview.value = null }
function resetRegisterPage() { page.value = 1 }

function handleHashChange() {
  const requested = location.hash.slice(1)
  if (requested === 'delivery') {
    settingsSection.value = 'delivery'
    view.value = 'settings'
    location.hash = 'settings'
    return
  }
  const next = requested as View
  if (views.includes(next)) {
    view.value = next
    if (next === 'updates') {
      loadUpdateStatus()
      startUpdateStatusRefresh()
    } else {
      stopUpdateStatusRefresh()
    }
  }
}

onMounted(() => {
  try { displaySettings.value = { ...displaySettings.value, ...JSON.parse(localStorage.getItem('sullairlink.display') || '{}') }; alarmSettings.value = { ...alarmSettings.value, ...JSON.parse(localStorage.getItem('sullairlink.alarm') || '{}') } } catch {}
  if (initialHash === 'delivery') location.hash = 'settings'
  window.addEventListener('hashchange', handleHashChange)
  refresh()
  if (view.value === 'updates') {
    loadUpdateStatus()
    startUpdateStatusRefresh()
  }
  liveTimer = window.setInterval(refreshLiveSnapshot, LIVE_REFRESH_MS)
})

onBeforeUnmount(() => {
  window.removeEventListener('hashchange', handleHashChange)
  if (liveTimer !== undefined) window.clearInterval(liveTimer)
  if (updatePollTimer !== undefined) window.clearInterval(updatePollTimer)
  stopUpdateStatusRefresh()
})
</script>

<template>
  <div class="shell">
    <aside class="side"><div class="brand">SULLAIRLINK</div><div class="side-sub">Operations monitor</div><nav><a v-for="item in views" :key="item" :class="{ active: view === item }" :href="`#${item}`">{{ pageInfo[item][0] }}</a></nav><div class="side-foot"><small>Last sample</small><br><span>{{ formatTimestamp(snapshot.time || '') || 'No data yet' }}</span></div></aside>
    <main class="main"><header class="top"><div><div class="eyebrow">Sullair compressor</div><h1>{{ title }}</h1><p>{{ subtitle }}</p></div><div class="top-actions"><span class="pill" :class="connected ? 'ok' : 'offline'">{{ connected ? 'Connected' : 'Communication offline' }}</span><button @click="refresh">{{ loading ? 'Refreshing…' : 'Refresh' }}</button></div></header>
      <div v-if="dataError" class="notice">{{ dataError }}</div>
      <div v-if="alarmItems.length" class="alarm-banner" role="status"><div><strong>{{ alarmItems.length }} abnormal condition{{ alarmItems.length === 1 ? '' : 's' }}</strong><span>{{ alarmItems[0].title }} · {{ alarmItems[0].detail }}</span></div><button class="alarm-link" @click="setView('alarms')">Open alarm summary</button></div>
      <section v-if="view === 'alarms'"><div class="card"><div class="section-head"><div><div class="eyebrow">Level 1 alarm summary</div><h2>Active abnormal conditions</h2></div><span class="pill" :class="alarmItems.length ? 'alarm' : 'ok'">{{ alarmItems.length ? `${alarmItems.length} active` : 'No active alarms' }}</span></div><div v-if="alarmItems.length" class="alarm-list"><div v-for="item in alarmItems" :key="item.title" class="alarm-row" :class="item.severity"><span class="alarm-symbol">{{ item.severity === 'critical' ? '!' : '⚠' }}</span><div><strong>{{ item.title }}</strong><p>{{ item.detail }}</p><small>Review controller communication and the source register before taking action.</small></div></div></div><div v-else class="empty"><h3>Normal monitoring state</h3><p>No controller fault or communication failure is currently reported.</p></div></div></section>
      <section v-if="view === 'overview'">
        <div class="card status-card">
          <div class="section-head">
            <div>
              <div class="eyebrow">Single-compressor pilot</div>
              <h2>{{ settings.connection.compressor_model || 'Not set' }}</h2>
              <div class="muted">Serial {{ settings.connection.compressor_serial_number || 'Not entered' }} | STS profile</div>
            </div>
          </div>
          <div class="muted">Last sample: {{ snapshot.time ? formatTimestamp(snapshot.time) : 'Waiting for first poll' }}</div>
        </div>
        <div class="context-strip">
          <div v-for="item in contextPoints" :key="item.key"><span class="context-label">{{ item.pilot_display_label || item.description || item.key }}</span><strong :class="{ 'alarm-text': item.pilot_dashboard_key === 'fault' && faultActive }">{{ contextValue(item) }}</strong></div>
        </div>
        <h2>Tracked process and status points</h2>
        <div class="grid metrics">
          <div v-for="item in liveMetrics" :key="item.key" class="card">
            <div class="metric-label">{{ label(item.pilot_dashboard_key || item.key, item.pilot_display_label || item.description || item.key) }}</div>
            <div class="metric-value">{{ value(item.pilot_dashboard_key || item.key) }}</div>
          </div>
        </div>
        <div class="grid cols overview-secondary-grid">
          <div class="card list">
            <h2>Tracked usage counters</h2>
            <div v-for="item in operationCounters" :key="item.key" class="row"><span>{{ item.pilot_display_label || item.description || item.key }}</span><strong>{{ counter(item.pilot_dashboard_key || item.key) }}</strong></div>
          </div>
          <div class="card">
            <div class="section-head"><h2>Telemetry delivery</h2><span class="pill" :class="deliveryState.className">{{ deliveryState.label }}</span></div>
            <div class="kv">
              <div><small>Pending events</small><strong>{{ delivery.queue?.pending || 0 }}</strong></div>
              <div><small>Failed events</small><strong>{{ delivery.queue?.failed || 0 }}</strong></div>
              <div><small>Acknowledged</small><strong>{{ delivery.queue?.acknowledged || 0 }}</strong></div>
              <div><small>Last successful delivery</small><strong>{{ delivery.last_success_at_utc ? formatTimestamp(delivery.last_success_at_utc) : 'None' }}</strong></div>
            </div>
            <div v-if="delivery.backlog_state === 'growing' || delivery.backlog_state === 'warning'" class="queue-warning" role="status">Delivery backlog needs attention: {{ (delivery.queue?.pending || 0) + (delivery.queue?.failed || 0) }} events are waiting. Retries are backing off; check the endpoint and network.</div>
            <div v-else-if="delivery.backlog_state === 'recovering'" class="queue-recovery" role="status">Delivery backlog is recovering: {{ (delivery.queue?.pending || 0) + (delivery.queue?.failed || 0) }} events remain. The warning clears at {{ delivery.backlog_recovery_threshold }} events.</div>
            <div class="toolbar"><button @click="openSettingsSection('delivery')">Data delivery settings and queue</button></div>
          </div>
        </div>
      </section>
      <section v-else-if="view === 'trends'"><div v-if="trendDefinitions.length" class="toolbar"><select v-model="trendKey" @change="loadHistory"><option v-for="item in trendDefinitions" :key="item.key" :value="item.key">{{ item.description || item.key }} ({{ historyCounts[item.key] }} samples)</option></select><button @click="loadHistory">Load history</button></div><div v-if="trendDefinitions.length" class="card"><div class="section-head"><h2>{{ trendDefinition?.description || 'Trend' }}</h2><span class="muted">{{ history.length }} samples</span></div><div v-if="historyError" class="notice">{{ historyError }}</div><TrendChart :observations="history" :unit="trendDefinition?.unit" :temperature-unit="displaySettings.temperatureUnit" /></div><div v-else class="card empty"><h2>No recorded trends</h2><p>Numeric history has not been recorded for any trend-capable register yet.</p></div></section>
      <section v-else-if="view === 'registers'"><div class="card"><div class="section-head"><div><h2>Compressor data map</h2><p class="muted">The full catalog is a reference. Pilot telemetry scope is declared in the collector and shown here from that selection.</p></div></div><div class="toolbar"><input v-model="search" placeholder="Search name, address, metric…" @input="resetRegisterPage"><select v-model="scope" @change="resetRegisterPage"><option value="all">All catalog entries</option><option value="pilot">Pilot tracked points ({{ pilotTrackedCount }})</option></select><select v-model="category" @change="resetRegisterPage"><option value="">All categories</option><option v-for="item in categories" :key="item" :value="item">{{ item }}</option></select><span class="pill">{{ filteredRegisters.length }} definitions</span></div><div class="table-wrap"><table><thead><tr><th>Register</th><th>Description</th><th>Documented / wire</th><th>Function</th><th>Unit</th><th>Pilot tracking</th><th>Catalog evidence</th></tr></thead><tbody><tr v-for="item in pagedRegisters" :key="item.key" @click="openRegister(item)"><td><strong>{{ item.key }}</strong></td><td>{{ item.description }}</td><td>{{ item.documented_address ?? item.address ?? '—' }} / {{ item.wire_address ?? '—' }}</td><td>{{ item.function_code }}</td><td>{{ item.unit || '—' }}</td><td>{{ trackingCadence(item) }}</td><td><span class="tag">{{ item.implementation_status || 'provisional' }}</span></td></tr></tbody></table></div><div class="toolbar"><button :disabled="page <= 1" @click="page--">Previous</button><span class="muted">Page {{ page }} of {{ pageCount }}</span><button :disabled="page >= pageCount" @click="page++">Next</button><span class="muted">Opening a row requests an on-demand, read-only preview.</span></div></div></section>
      <section v-else-if="view === 'diagnostics'"><div class="grid cols"><div class="card"><h2>Collector</h2><div class="kv"><div><small>Connection</small><strong>{{ connected ? 'Connected' : 'Offline' }}</strong></div><div><small>Collector</small><strong>{{ snapshot.collector?.running ? 'Running' : 'Stopped' }}</strong></div><div><small>Recording</small><strong>{{ snapshot.collector?.recording_enabled ? 'Enabled' : 'Disabled' }}</strong></div><div><small>Last update</small><strong>{{ snapshot.time ? formatTimestamp(snapshot.time) : '—' }}</strong></div></div></div><div class="card"><h2>Connection</h2><div class="kv"><div v-for="(value, key) in diagnostics.connection" :key="key"><small>{{ key }}</small><strong>{{ value }}</strong></div></div></div></div><div class="card"><h2>Database and catalog</h2><pre>{{ JSON.stringify({ database: diagnostics.database, catalog: diagnostics.catalog }, null, 2) }}</pre></div></section>
      <section v-else-if="view === 'identity'"><div class="grid cols"><div class="card"><h2>In-scope compressor</h2><p class="muted">Configured asset identity used in telemetry batches.</p><div class="kv"><div><small>Name</small><strong>{{ settings.connection.compressor_name || 'Not set' }}</strong></div><div><small>Model</small><strong>{{ settings.connection.compressor_model || 'Not set' }}</strong></div><div><small>Serial number</small><strong>{{ settings.connection.compressor_serial_number || 'Not entered' }}</strong></div><div><small>Register profile</small><strong>STS</strong></div></div></div><div class="card"><h2>STS controller identity registers</h2><p class="muted">The current data map contains no STS controller identity register definitions. Compressor model and serial above come from configured asset metadata.</p><div v-if="identityRegisters.length" class="list"><div v-for="item in identityRegisters" :key="item.key" class="row" @click="openRegister(item)"><span>{{ item.description }} ({{ item.documented_address ?? item.address }})</span><strong>{{ item.key }}</strong></div></div><div v-else class="empty">No STS controller identity registers are cataloged.</div></div></div><div class="card"><h2>Other controller profile definitions</h2><p class="muted">These definitions are in the full catalog and data map; they are not assigned to this compressor's STS pilot profile.</p><div class="table-wrap"><table><thead><tr><th>Register</th><th>Description</th><th>Address</th><th>Type</th><th>Catalog evidence</th></tr></thead><tbody><tr v-for="item in otherProfileIdentityRegisters" :key="item.key" @click="openRegister(item)"><td>{{ item.key }}</td><td>{{ item.description }}</td><td>{{ item.address }}</td><td>{{ item.raw_type || '—' }}</td><td>{{ item.implementation_status }}</td></tr><tr v-if="!otherProfileIdentityRegisters.length"><td colspan="5" class="empty">No other profile identity definitions are cataloged.</td></tr></tbody></table></div></div></section>
      <section v-else-if="view === 'settings'">
        <nav class="settings-tabs" aria-label="Settings sections">
          <button v-for="item in settingsSections" :key="item.key" type="button" :aria-current="settingsSection === item.key ? 'page' : undefined" :class="{ active: settingsSection === item.key }" @click="settingsSection = item.key">{{ item.label }}</button>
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
            <h2>Collection</h2><p class="muted">Runtime collector settings. Changes affect local polling only.</p>
            <div class="form-grid">
              <label>Live poll interval (seconds)<input v-model.number="settings.collection.fast_interval_seconds" type="number" min="1" max="60"></label>
              <label>Counter poll interval (seconds)<input v-model.number="settings.collection.counter_interval_seconds" type="number" min="10" max="3600"></label>
              <label>Connection timeout (seconds)<input v-model.number="settings.collection.timeout_seconds" type="number" min="0.5" max="10" step="0.5"></label>
            </div>
            <button @click="saveSettings">{{ settingsLoading ? 'Applying...' : 'Apply collection settings' }}</button>
          </div>
          <div class="card">
            <h2>Recording and history</h2><p class="muted">Recording changes local SQLite storage only; it never writes to the compressor.</p>
            <label class="switch"><span>Save data</span><input type="checkbox" v-model="settings.collection.recording_enabled"></label>
            <div class="form-grid"><label>Retention period (days)<input v-model.number="settings.retention_days" type="number" min="1" max="3650"></label></div>
            <div class="kv">
              <div><small>Database path</small><strong>{{ settings.database.path || '-' }}</strong></div>
              <div><small>Database size</small><strong>{{ settings.database.size_bytes || 0 }} bytes</strong></div>
              <div><small>Recorded observations</small><strong>{{ settings.database.tables?.register_observations || 0 }}</strong></div>
            </div>
            <button class="danger-action" @click="purgeHistory">Purge older history</button>
          </div>
        </div>

        <div v-else-if="settingsSection === 'display'" class="settings-grid">
          <div class="card">
            <h2>Display preferences</h2><p class="muted">Saved in this browser; they do not change controller values.</p>
            <div class="form-grid">
              <label>Units<select v-model="displaySettings.unitSystem"><option value="imperial">Imperial</option><option value="metric">Metric</option></select></label>
              <label>Temperature<select v-model="displaySettings.temperatureUnit"><option value="F">Fahrenheit (F)</option><option value="C">Celsius (C)</option></select></label>
              <label>Time zone<input v-model="displaySettings.timeZone" type="text"></label>
              <label>Decimal precision<input v-model.number="displaySettings.precision" type="number" min="0" max="4"></label>
              <label>Stale-data threshold (seconds)<input v-model.number="displaySettings.staleSeconds" type="number" min="5" max="300"></label>
              <label>Startup page<select v-model="displaySettings.startupView"><option v-for="item in views" :key="item" :value="item">{{ pageInfo[item][0] }}</option></select></label>
            </div>
            <button @click="saveDisplaySettings">Save display preferences</button>
          </div>
        </div>

        <div v-else-if="settingsSection === 'alarms'" class="settings-grid">
          <div class="card">
            <h2>Alarm behavior</h2><p class="muted">Alarm presentation preferences are local to this browser.</p>
            <div class="form-grid"><label>Communication-failure delay (seconds)<input v-model.number="alarmSettings.communicationDelaySeconds" type="number" min="0" max="300"></label></div>
            <label class="switch"><span>Show abnormal-condition banner</span><input type="checkbox" v-model="alarmSettings.bannerEnabled"></label>
            <button @click="saveAlarmSettings">Save alarm preferences</button>
          </div>
        </div>
        <div v-else-if="settingsSection === 'delivery'" class="delivery-settings-page">
          <DeliverySettings :delivery="delivery" @saved="delivery = $event" />
          <div class="settings-grid">
            <div class="card">
              <h2>Delivery status</h2>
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
              <p class="muted">Completed local polls are queued before delivery. A temporary Wi-Fi or API outage does not discard queued data.</p>
              <div class="kv">
                <div><small>Queued total</small><strong>{{ delivery.queue?.total || 0 }}</strong></div>
                <div><small>Pending</small><strong>{{ delivery.queue?.pending || 0 }}</strong></div>
                <div><small>Failed</small><strong>{{ delivery.queue?.failed || 0 }}</strong></div>
                <div><small>Acknowledged</small><strong>{{ delivery.queue?.acknowledged || 0 }}</strong></div>
                <div><small>Last successful delivery</small><strong>{{ delivery.last_success_at_utc ? formatTimestamp(delivery.last_success_at_utc) : 'None' }}</strong></div>
                <div><small>Worker</small><strong>{{ delivery.worker_running ? 'Running' : 'Stopped' }}</strong></div>
              </div>
              <div v-if="delivery.backlog_state === 'growing' || delivery.backlog_state === 'warning'" class="queue-warning" role="status">Backlog warning: {{ (delivery.queue?.pending || 0) + (delivery.queue?.failed || 0) }} events waiting. Failed events retry with bounded backoff, up to one hour.</div>
              <div v-else-if="delivery.backlog_state === 'recovering'" class="queue-recovery" role="status">Backlog is recovering. The warning clears when the queue reaches {{ delivery.backlog_recovery_threshold }} or fewer events.</div>
              <div v-else class="queue-recovery" role="status">Queue is below the backlog warning threshold of {{ delivery.backlog_warning_threshold }} waiting events.</div>
              <div v-if="delivery.last_error" class="notice">{{ delivery.last_error }}</div>
            </div>
          </div>
        </div>
        <OperatorTerminology v-else :labels="operatorLabels" @saved="applyOperatorLabels" />
        <div v-if="settingsMessage" class="notice" role="status">{{ settingsMessage }}</div>
      </section>
      <section v-else-if="view === 'updates'">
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
      </section>
    </main>
  </div>
  <div v-if="selected" class="modal-back" @click.self="closeModal"><div class="modal"><div class="modal-head"><div><div class="eyebrow">Register definition</div><h2>{{ selected.description || selected.key }}</h2><div class="muted">{{ selected.key }}</div></div><button class="close" @click="closeModal">×</button></div><div class="kv modal-grid"><div v-for="item in [['Documented address',selected.documented_address ?? selected.address],['Wire address',selected.wire_address],['Width',selected.width],['Function',selected.function_code],['Category',selected.category],['Metric',selected.metric],['Unit',selected.unit],['Scale',selected.scale],['Raw type',selected.raw_type],['Access',selected.access],['Status',selected.implementation_status]]" :key="item[0]"><small>{{ item[0] }}</small><strong>{{ item[1] ?? '—' }}</strong></div></div><div class="live"><div class="eyebrow">Live data preview</div><strong v-if="previewLoading">Reading…</strong><strong v-else>{{ livePreview?.value ?? '—' }} {{ livePreview?.unit || '' }}</strong><div class="muted">Raw: {{ JSON.stringify(livePreview?.raw) || '—' }}</div><div v-if="livePreview?.error" class="notice">{{ livePreview.error }}</div><button @click="openRegister(selected!)">Refresh live value</button></div><p class="notice">{{ selected.notes || 'Verify provisional mappings against the HMI before relying on this value.' }}</p></div></div>
</template>
