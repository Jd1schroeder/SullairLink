<script setup lang="ts">
import type { Snapshot } from '../api'

const props = defineProps<{ snapshot: Snapshot }>()

const metrics = [
  ['Motor speed', null, 'Not mapped'],
  ['Motor current', 'vfd_current', 'STS register 53099'],
  ['Frequency', null, 'Not mapped'],
  ['Motor temperature protection', 'vfd_temperature_protection', 'STS register 53100'],
  ['Drive temperature', null, 'Not mapped'],
  ['DC-link voltage', 'vfd_dc_link_voltage', 'STS register 53092'],
] as const

function display(key: string | null) {
  if (!key) return 'Not mapped'
  const item = props.snapshot.values?.[key]
  if (!item || item.value === undefined || item.value === null) return '—'
  if (typeof item.value === 'number' && Number.isFinite(item.value)) {
    return `${item.value.toFixed(1)}${item.unit ? ` ${item.unit}` : ''}`
  }
  return `${item.value}${item.unit ? ` ${item.unit}` : ''}`
}
</script>

<template>
<section class="vsd-status" aria-labelledby="vsd-status-heading">
  <div class="section-head">
    <div>
      <div class="eyebrow">Documented WS Controller values</div>
      <h2 id="vsd-status-heading">Main motor VSD status</h2>
    </div>
    <span class="muted">Read-only diagnostic view</span>
  </div>
  <div class="grid vsd-grid">
    <div v-for="metric in metrics" :key="metric[0]" class="card vsd-metric" :class="{ 'vsd-unmapped': !metric[1] }">
      <div class="metric-label">{{ metric[0] }}</div>
      <div class="metric-value">{{ display(metric[1]) }}</div>
      <div class="metric-meta">{{ metric[2] }}<span v-if="metric[1]"> · live snapshot</span></div>
    </div>
  </div>
  <div class="vsd-note muted">Validated values use the installed controller’s STS status block. Speed, frequency, and drive temperature remain intentionally unmapped until confirmed against a simultaneous HMI capture.</div>
</section>
</template>
