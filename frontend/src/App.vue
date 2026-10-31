<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, type Catalog, type Observation, type RegisterDefinition, type Snapshot } from './api'

type View = 'overview' | 'trends' | 'registers' | 'diagnostics' | 'identity' | 'settings'
const views: View[] = ['overview', 'trends', 'registers', 'diagnostics', 'identity', 'settings']
const view = ref<View>((location.hash.slice(1) as View) || 'overview')
const snapshot = ref<Snapshot>({})
const catalog = ref<Catalog>({ registers: [] })
const diagnostics = ref<Record<string, any>>({})
const history = ref<Observation[]>([])
const historyError = ref('')
const selected = ref<RegisterDefinition | null>(null)
const livePreview = ref<Record<string, any> | null>(null)
const search = ref('')
const category = ref('')
const status = ref('')
const page = ref(1)
const pageSize = 50
const loading = ref(false)
const previewLoading = ref(false)
const dataError = ref('')

const pageInfo: Record<View, [string, string]> = {
  overview: ['Overview', 'Live operating condition and recent activity'],
  trends: ['Trends', 'Recorded SQLite history for selected metrics'],
  registers: ['Register explorer', 'Definitions, addresses, decoders, and live values'],
  diagnostics: ['Diagnostics', 'Collector, database, and connection health'],
  identity: ['Identity', 'Controller, software, and machine identity records'],
  settings: ['Settings', 'Collection behavior and connection profile'],
}
const title = computed(() => pageInfo[view.value][0])
const subtitle = computed(() => pageInfo[view.value][1])
const connected = computed(() => !!snapshot.value.connected)
const faultActive = computed(() => { const raw = snapshot.value.values?.fault?.value; return raw !== undefined && raw !== null && Number(raw) !== 0 })
const faultLabel = computed(() => faultActive.value ? `Fault code ${snapshot.value.values?.fault?.value}` : 'No active fault')
const categories = computed(() => [...new Set(catalog.value.registers.map((x) => x.category).filter(Boolean))].sort())
const filteredRegisters = computed(() => catalog.value.registers.filter((item) => {
  const haystack = JSON.stringify(item).toLowerCase()
  return (!search.value || haystack.includes(search.value.toLowerCase())) &&
    (!category.value || item.category === category.value) &&
    (!status.value || (item.implementation_status || 'provisional') === status.value)
}))
const pageCount = computed(() => Math.max(1, Math.ceil(filteredRegisters.value.length / pageSize)))
const pagedRegisters = computed(() => {
  const start = (page.value - 1) * pageSize
  return filteredRegisters.value.slice(start, start + pageSize)
})
const trendDefinitions = computed(() => catalog.value.registers.filter((x) => x.unit || x.metric))
const trendKey = ref('')
const trendDefinition = computed(() => trendDefinitions.value.find((x) => x.key === trendKey.value))
const identityRegisters = computed(() => catalog.value.registers.filter((x) => /identity|serial|software|part|model|controller/i.test(`${x.key} ${x.description} ${x.metric} ${x.category}`)))
const liveMetrics: Array<[string, string]> = [['Package pressure', 'discharge'], ['Sump pressure', 'sump'], ['Discharge temperature', 'temperature'], ['Power', 'power'], ['Motor current', 'current'], ['Air delivery', 'airflow'], ['Operating state', 'state'], ['Operating mode', 'mode']]
const operationCounters: Array<[string, string]> = [['Machine powered', 'machine_hours'], ['Compressor enabled', 'enabled_hours'], ['Motor running', 'run_hours'], ['Compressor loaded', 'loaded_hours']]

function setView(next: View) { view.value = next; location.hash = next; if (next === 'trends' && !history.value.length) loadHistory() }
function value(key: string, fallback = '—') { return snapshot.value.values?.[key]?.value ?? fallback }
function counter(key: string) { return snapshot.value.counters?.[key]?.formatted ?? '—' }
function escapeHtml(value: unknown) { return String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c] || c)) }
function formatTime(value: string) { const date = new Date(value); return Number.isNaN(date.getTime()) ? value.slice(11, 16) : date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) }
async function refresh() {
  loading.value = true; dataError.value = ''
  try {
    snapshot.value = await api<Snapshot>('/api/read')
    catalog.value = await api<Catalog>('/api/registers')
    diagnostics.value = await api<Record<string, any>>('/api/diagnostics')
    if (!trendKey.value) trendKey.value = ['package_discharge_pressure', 'sump_pressure', 'vfd_motor_current', 'package_power'].find((key) => trendDefinitions.value.some((x) => x.key === key)) || trendDefinitions.value[0]?.key || ''
    if (view.value === 'trends') await loadHistory()
  } catch (error) { dataError.value = String(error) } finally { loading.value = false }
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
function chartPoints() { const rows = [...history.value].filter((x) => x.decoded_numeric !== null && x.decoded_numeric !== undefined).reverse(); if (!rows.length) return null; const w = 900, h = 270, px = 55, py = 28, bottom = 45, values = rows.map((x) => Number(x.decoded_numeric)), min = Math.min(...values), max = Math.max(...values), span = max - min || 1; const xAt = (i: number) => px + i * (w - px * 2) / Math.max(rows.length - 1, 1); const yAt = (v: number) => h - bottom - (v - min) * (h - py - bottom) / span; const ticks = Array.from({ length: Math.min(5, rows.length) }, (_, i) => Math.round(i * (rows.length - 1) / Math.max(Math.min(5, rows.length) - 1, 1))); return { rows, min, max, points: rows.map((x, i) => `${xAt(i)},${yAt(Number(x.decoded_numeric))}`).join(' '), ticks, xAt, yAt, formatTime } }

onMounted(() => { window.addEventListener('hashchange', () => { const next = location.hash.slice(1) as View; if (views.includes(next)) view.value = next }); refresh() })
</script>

<template>
  <div class="shell">
    <aside class="side"><div class="brand">SULLAIRLINK</div><div class="side-sub">Operations monitor</div><nav><a v-for="item in views" :key="item" :class="{ active: view === item }" :href="`#${item}`">{{ pageInfo[item][0] }}</a></nav><div class="side-foot"><span class="dot" :class="{ ok: connected }"></span>{{ connected ? 'Connected' : 'Offline' }}<br><span>{{ snapshot.time || 'No data yet' }}</span></div></aside>
    <main class="main"><header class="top"><div><div class="eyebrow">Sullair compressor</div><h1>{{ title }}</h1><p>{{ subtitle }}</p></div><div class="top-actions"><span class="pill" :class="connected ? 'ok' : 'offline'">{{ connected ? 'Connected' : 'Communication offline' }}</span><button @click="refresh">{{ loading ? 'Refreshing…' : 'Refresh' }}</button></div></header>
      <div v-if="dataError" class="notice">{{ dataError }}</div>
      <section v-if="view === 'overview'"><div class="card status-card"><div class="eyebrow">Level 1 · compressor overview</div><div class="status-value">{{ connected ? 'Communication healthy' : 'Communication unavailable' }}</div><div class="muted">{{ connected ? 'Live values are available from the controller.' : 'No current values can be confirmed from the controller.' }} Last update: {{ snapshot.time || '—' }}</div></div><div class="context-strip"><div><span class="context-label">Controller communication</span><strong>{{ connected ? 'Connected' : 'Offline' }}</strong></div><div><span class="context-label">Active alarm / fault</span><strong :class="{ 'alarm-text': faultActive }">{{ faultLabel }}</strong></div><div><span class="context-label">Operating state</span><strong>{{ value('state') }} · mode {{ value('mode') }}</strong></div></div><h2>Primary operating values</h2><div class="grid metrics"><div v-for="item in liveMetrics" :key="item[0]" class="card"><div class="metric-label">{{ item[0] }}</div><div class="metric-value">{{ value(item[1]) }}</div><div class="metric-meta">Live value · {{ snapshot.time || 'waiting for data' }}</div></div></div><h2>Operating time</h2><div class="grid cols"><div class="card list"><div v-for="item in operationCounters" :key="item[0]" class="row"><span>{{ item[0] }}</span><strong>{{ counter(item[1]) }}</strong></div></div><div class="card"><h3>Drill-down displays</h3><p class="muted">Use detail displays for trends, register references, and diagnostics. No control actions are exposed here.</p><div class="toolbar"><button @click="setView('trends')">Open trends</button><button @click="setView('registers')">Register details</button><button @click="setView('diagnostics')">System diagnostics</button></div></div></div></section>
      <section v-else-if="view === 'trends'"><div class="toolbar"><select v-model="trendKey" @change="loadHistory"><option v-for="item in trendDefinitions" :key="item.key" :value="item.key">{{ item.description || item.key }}</option></select><button @click="loadHistory">Load history</button></div><div class="card"><div class="section-head"><h2>{{ trendDefinition?.description || 'Trend' }}</h2><span class="muted">{{ history.length }} samples</span></div><div v-if="historyError" class="notice">{{ historyError }}</div><div v-if="!chartPoints()" class="empty">No recorded history for this register yet.</div><svg v-else class="chart" viewBox="0 0 900 270" preserveAspectRatio="none"><line x1="55" y1="28" x2="55" y2="225" stroke="#304052"/><line x1="55" y1="225" x2="845" y2="225" stroke="#304052"/><polyline :points="chartPoints()!.points" fill="none" stroke="#35b9d4" stroke-width="3"/><text x="47" y="28" text-anchor="end" fill="#a8b4c2">{{ chartPoints()!.max.toFixed(2) }}</text><text x="47" y="225" text-anchor="end" fill="#a8b4c2">{{ chartPoints()!.min.toFixed(2) }}</text><g v-for="index in chartPoints()!.ticks" :key="index"><line :x1="chartPoints()!.xAt(index)" y1="225" :x2="chartPoints()!.xAt(index)" y2="230" stroke="#607080"/><text :x="chartPoints()!.xAt(index)" y="258" text-anchor="middle" fill="#a8b4c2">{{ formatTime(chartPoints()!.rows[index].captured_at_utc) }}</text></g></svg></div></section>
      <section v-else-if="view === 'registers'"><div class="toolbar"><input v-model="search" placeholder="Search name, address, metric…" @input="resetRegisterPage"><select v-model="category" @change="resetRegisterPage"><option value="">All categories</option><option v-for="item in categories" :key="item" :value="item">{{ item }}</option></select><select v-model="status" @change="resetRegisterPage"><option value="">All statuses</option><option value="documented">Documented</option><option value="provisional">Provisional</option></select><span class="pill">{{ filteredRegisters.length }} definitions</span></div><div class="table-wrap"><table><thead><tr><th>Register</th><th>Description</th><th>Address</th><th>Function</th><th>Unit</th><th>Status</th></tr></thead><tbody><tr v-for="item in pagedRegisters" :key="item.key" @click="openRegister(item)"><td><strong>{{ item.key }}</strong></td><td>{{ item.description }}</td><td>{{ item.address }} / {{ item.wire_address }}</td><td>{{ item.function_code }}</td><td>{{ item.unit || '—' }}</td><td><span class="tag">{{ item.implementation_status || 'provisional' }}</span></td></tr></tbody></table></div><div class="toolbar"><button :disabled="page <= 1" @click="page--">Previous</button><span class="muted">Page {{ page }} of {{ pageCount }}</span><button :disabled="page >= pageCount" @click="page++">Next</button><span class="muted">Only visible rows are rendered; live reads occur after opening a row.</span></div></section>
      <section v-else-if="view === 'diagnostics'"><div class="grid cols"><div class="card"><h2>Collector</h2><div class="kv"><div><small>Connection</small><strong>{{ connected ? 'Connected' : 'Offline' }}</strong></div><div><small>Collector</small><strong>{{ snapshot.collector?.running ? 'Running' : 'Stopped' }}</strong></div><div><small>Recording</small><strong>{{ snapshot.collector?.recording_enabled ? 'Enabled' : 'Disabled' }}</strong></div><div><small>Last update</small><strong>{{ snapshot.time || '—' }}</strong></div></div></div><div class="card"><h2>Connection</h2><div class="kv"><div v-for="(value, key) in diagnostics.connection" :key="key"><small>{{ key }}</small><strong>{{ value }}</strong></div></div></div></div><div class="card"><h2>Database and catalog</h2><pre>{{ JSON.stringify({ database: diagnostics.database, catalog: diagnostics.catalog }, null, 2) }}</pre></div></section>
      <section v-else-if="view === 'identity'"><div class="card"><h2>Controller and software information</h2><p class="muted">Definitions likely to contain model, serial, hardware, and software identity.</p><div class="table-wrap"><table><thead><tr><th>Register</th><th>Description</th><th>Address</th><th>Type</th></tr></thead><tbody><tr v-for="item in identityRegisters" :key="item.key" @click="openRegister(item)"><td>{{ item.key }}</td><td>{{ item.description }}</td><td>{{ item.address }}</td><td>{{ item.raw_type || '—' }}</td></tr><tr v-if="!identityRegisters.length"><td colspan="4" class="empty">No identity definitions are cataloged yet.</td></tr></tbody></table></div></div></section>
      <section v-else><div class="grid cols"><div class="card"><h2>Data recording</h2><p class="muted">Recording writes completed polls to the local SQLite history database.</p><label class="switch"><span>Save data</span><input type="checkbox" :checked="snapshot.collector?.recording_enabled" @change="toggleLogging(($event.target as HTMLInputElement).checked)"></label></div><div class="card"><h2>Connection profile</h2><div class="kv"><div><small>Host</small><strong>169.254.1.3</strong></div><div><small>Port</small><strong>502</strong></div><div><small>Device ID</small><strong>1</strong></div><div><small>Mode</small><strong>Read-only</strong></div></div></div></div></section>
    </main>
  </div>
  <div v-if="selected" class="modal-back" @click.self="closeModal"><div class="modal"><div class="modal-head"><div><div class="eyebrow">Register definition</div><h2>{{ selected.description || selected.key }}</h2><div class="muted">{{ selected.key }}</div></div><button class="close" @click="closeModal">×</button></div><div class="kv modal-grid"><div v-for="item in [['Documented address',selected.address],['Wire address',selected.wire_address],['Width',selected.width],['Function',selected.function_code],['Category',selected.category],['Metric',selected.metric],['Unit',selected.unit],['Scale',selected.scale],['Raw type',selected.raw_type],['Access',selected.access],['Status',selected.implementation_status]]" :key="item[0]"><small>{{ item[0] }}</small><strong>{{ item[1] ?? '—' }}</strong></div></div><div class="live"><div class="eyebrow">Live data preview</div><strong v-if="previewLoading">Reading…</strong><strong v-else>{{ livePreview?.value ?? '—' }} {{ livePreview?.unit || '' }}</strong><div class="muted">Raw: {{ JSON.stringify(livePreview?.raw) || '—' }}</div><div v-if="livePreview?.error" class="notice">{{ livePreview.error }}</div><button @click="openRegister(selected!)">Refresh live value</button></div><p class="notice">{{ selected.notes || 'Verify provisional mappings against the HMI before relying on this value.' }}</p></div></div>
</template>
