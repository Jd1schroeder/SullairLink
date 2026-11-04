<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import type { Snapshot } from '../api'

const props = defineProps<{ snapshot: Snapshot; labels?: Record<string, string> }>()
const scanLoading = ref(false)
const scanError = ref('')
type ScanResult = { connected?: boolean; start?: number; end?: number; rpm_candidates?: Array<{ documented_address: number; raw: number }>; temperature_candidates?: Array<{ documented_address: number; raw: number; possible_fahrenheit?: number | null }>; error?: string }
type ScanJob = { job_id?: string; status?: string; error?: string; result?: ScanResult }
const scanResult = ref<ScanResult | null>(null)
let pollTimer: number | undefined

const metrics = [
  ['Motor speed', 'vfd_motor_speed', 'STS register 53089'],
  ['Motor current', 'vfd_current', 'STS register 53099'],
  ['Frequency', 'vfd_frequency', 'STS register 53103'],
  ['Motor temperature protection', 'vfd_temperature_protection', 'STS register 53100'],
  ['Drive temperature', 'vfd_drive_temperature', 'STS register 53105 · 1/16°F'],
  ['DC-link voltage', 'vfd_dc_link_voltage', 'STS register 53092'],
] as const

function label(key: string, fallback: string) { return props.labels?.[key] || fallback }

function display(key: string | null) {
  if (!key) return 'Not mapped'
  const item = props.snapshot.values?.[key]
  if (key === 'vfd_frequency') {
    const speed = Number(props.snapshot.values?.vfd_motor_speed?.value)
    const current = Number(props.snapshot.values?.vfd_current?.value)
    if (speed === 0 && current === 0) return '0.0 Hz'
  }
  if (!item || item.value === undefined || item.value === null) return '—'
  if (typeof item.value === 'number' && Number.isFinite(item.value)) {
    return `${item.value.toFixed(1)}${item.unit ? ` ${item.unit}` : ''}`
  }
  return `${item.value}${item.unit ? ` ${item.unit}` : ''}`
}

async function scanVsdRange() {
  scanLoading.value = true
  scanError.value = ''
  try {
    const response = await fetch('/api/vfd-scan', { method: 'POST', cache: 'no-store' })
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    let job = await response.json() as ScanJob
    while (job.status === 'pending' || job.status === 'running') {
      await new Promise<void>((resolve) => { pollTimer = window.setTimeout(resolve, 500) })
      if (!job.job_id) break
      const statusResponse = await fetch(`/api/vfd-scan?job=${encodeURIComponent(job.job_id)}`, { cache: 'no-store' })
      if (!statusResponse.ok) throw new Error(`HTTP ${statusResponse.status}`)
      job = await statusResponse.json() as ScanJob
    }
    if (job.status === 'completed') scanResult.value = job.result || null
    if (job.error) scanError.value = job.error
  } catch (error) {
    scanError.value = String(error)
  } finally {
    scanLoading.value = false
  }
}

onBeforeUnmount(() => {
  if (pollTimer !== undefined) window.clearTimeout(pollTimer)
})
</script>

<template>
<section class="vsd-status" aria-labelledby="vsd-status-heading">
  <div class="section-head">
    <div>
      <div class="eyebrow">Installed STS controller values</div>
      <h2 id="vsd-status-heading">Main motor VSD status</h2>
    </div>
    <span class="muted">Read-only diagnostic view</span>
  </div>
  <div class="grid vsd-grid">
    <div v-for="metric in metrics" :key="metric[0]" class="card vsd-metric" :class="{ 'vsd-unmapped': !metric[1] }">
      <div class="metric-label">{{ label(metric[1], metric[0]) }}</div>
      <div class="metric-value">{{ display(metric[1]) }}</div>
      <div class="metric-meta">{{ metric[2] }}<span v-if="metric[1]"> · live snapshot</span></div>
    </div>
  </div>
  <div class="vsd-actions">
    <button @click="scanVsdRange" :disabled="scanLoading">{{ scanLoading ? 'Scanning VSD registers…' : 'Scan VSD status registers' }}</button>
    <span class="muted">Read-only scan through the dashboard connection; it may take several seconds.</span>
  </div>
  <div v-if="scanError" class="notice">{{ scanError }}</div>
  <div v-if="scanResult?.connected" class="vsd-scan-result">
    <strong>Scan {{ scanResult.start }}–{{ scanResult.end }} completed</strong>
    <span v-if="scanResult.rpm_candidates?.length">Potential RPM-range raw values: {{ scanResult.rpm_candidates.map(item => `${item.documented_address}=${item.raw}`).join(', ') }}</span>
    <span v-else>No raw values in the 2000–2600 RPM candidate range.</span>
    <span v-if="scanResult.temperature_candidates?.length">Potential 139.8°F encodings: {{ scanResult.temperature_candidates.map(item => `${item.documented_address}=${item.raw} → ${item.possible_fahrenheit}°F`).join(', ') }}</span>
    <span v-else>No raw values matched the likely 139.8°F encodings.</span>
  </div>
  <div class="vsd-note muted">VSD values are confirmed against both compressor HMIs. Drive temperature uses STS register 53105 with 1/16°F scaling; adjacent 53106 returned the same scan value.</div>
</section>
</template>
