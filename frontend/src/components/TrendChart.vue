<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { DataZoomComponent, GridComponent, TooltipComponent } from 'echarts/components'
import { SVGRenderer } from 'echarts/renderers'
import type { Observation } from '../api'

echarts.use([LineChart, DataZoomComponent, GridComponent, TooltipComponent, SVGRenderer])

const props = defineProps<{ observations: Observation[]; unit?: string; temperatureUnit?: string; timeZone?: string }>()
const host = ref<HTMLElement | null>(null)
let chart: echarts.ECharts | null = null
let resizeObserver: ResizeObserver | null = null

function displayedUnit() {
  return ['degf', 'degc'].includes((props.unit || '').toLowerCase())
    ? `°${props.temperatureUnit || 'F'}`
    : props.unit
}
function displayedValue(raw: unknown) {
  const value = Number(raw)
  if (!Number.isFinite(value)) return value
  const source = (props.unit || '').toLowerCase()
  if (source === 'degf' && props.temperatureUnit === 'C') return (value - 32) * 5 / 9
  if (source === 'degc' && props.temperatureUnit === 'F') return value * 9 / 5 + 32
  return value
}
function formatChartTime(value: unknown) {
  const timestamp = typeof value === 'number' ? value : new Date(String(value)).getTime()
  if (!Number.isFinite(timestamp)) return String(value ?? '')
  try {
    return new Intl.DateTimeFormat(undefined, {
      timeZone: props.timeZone || 'UTC', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
    }).format(timestamp)
  } catch {
    return new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }).format(timestamp)
  }
}
function formatTooltip(params: unknown, unit: string) {
  const point = (Array.isArray(params) ? params[0] : params) as { value?: unknown; axisValue?: unknown } | undefined
  if (!point) return ''
  const tuple = Array.isArray(point.value) ? point.value : undefined
  const timestamp = tuple?.[0] ?? point.axisValue
  const value = Number(tuple?.[1] ?? point.value)
  if (!Number.isFinite(value)) return ''
  const safeUnit = unit.replace(/[&<>"']/g, (character) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[character] || character)
  return `${formatChartTime(timestamp)}<br />${value.toFixed(2)}${safeUnit ? ` ${safeUnit}` : ''}`
}

function renderChart() {
  if (!host.value) return
  if (!props.observations.length) { chart?.clear(); return }
  if (!host.value.clientWidth || !host.value.clientHeight) return
  chart ??= echarts.init(host.value, undefined, { renderer: 'svg' })
  const unit = displayedUnit()
  const data = props.observations
    .filter((item) => item.status === 'gap' || (item.decoded_numeric !== null && item.decoded_numeric !== undefined))
    .slice()
    .sort((left, right) => left.captured_at_utc.localeCompare(right.captured_at_utc))
    .map((item) => [item.captured_at_utc, item.status === 'gap' ? null : displayedValue(item.decoded_numeric)])
  chart.setOption({
    animation: false,
    backgroundColor: '#edf0f1',
    grid: { left: 62, right: 24, top: 40, bottom: 70, containLabel: true },
    tooltip: { trigger: 'axis', formatter: (params: unknown) => formatTooltip(params, unit || ''), axisPointer: { type: 'line', lineStyle: { color: '#778187', width: 1 } }, backgroundColor: '#f5f6f6', borderColor: '#aeb8bd', borderWidth: 1, textStyle: { color: '#252b2e' } },
    xAxis: { type: 'time', boundaryGap: false, axisLine: { lineStyle: { color: '#778187' } }, axisTick: { lineStyle: { color: '#778187' } }, axisLabel: { color: '#5e696e', hideOverlap: true, formatter: (value: string | number) => formatChartTime(value) }, splitLine: { show: false } },
    yAxis: { type: 'value', scale: true, name: unit || '', nameTextStyle: { color: '#5e696e' }, axisLine: { show: true, lineStyle: { color: '#778187' } }, axisLabel: { color: '#5e696e' }, splitLine: { lineStyle: { color: '#d6dcde' } } },
    dataZoom: [{ type: 'inside', filterMode: 'none' }, { type: 'slider', height: 16, bottom: 18, labelFormatter: (value: number) => formatChartTime(value), borderColor: '#aeb8bd', backgroundColor: '#e1e6e8', fillerColor: '#c5d2d6', handleStyle: { color: '#2f6474' }, textStyle: { color: '#5e696e' } }],
    series: [{ type: 'line', data, showSymbol: false, smooth: false, connectNulls: false, lineStyle: { color: '#2f6474', width: 2 }, itemStyle: { color: '#2f6474' }, emphasis: { focus: 'series' } }],
  }, true)
}
function resize() {
  if (!host.value?.clientWidth || !host.value.clientHeight) return
  if (chart) chart.resize()
  else renderChart()
}
onMounted(async () => {
  await nextTick()
  renderChart()
  resizeObserver = new ResizeObserver(resize)
  if (host.value) resizeObserver.observe(host.value)
  window.addEventListener('resize', resize)
})
watch(() => [props.observations, props.unit, props.temperatureUnit, props.timeZone], renderChart, { deep: true })
onBeforeUnmount(() => { window.removeEventListener('resize', resize); resizeObserver?.disconnect(); chart?.dispose(); chart = null })
</script>
<template><div ref="host" class="trend-chart"><div v-if="!observations.length" class="empty">No recorded history for this register yet.</div></div></template>
