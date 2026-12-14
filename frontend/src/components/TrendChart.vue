<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { DataZoomComponent, GridComponent, TooltipComponent } from 'echarts/components'
import { SVGRenderer } from 'echarts/renderers'
import type { Observation } from '../api'

echarts.use([LineChart, DataZoomComponent, GridComponent, TooltipComponent, SVGRenderer])

const props = defineProps<{ observations: Observation[]; loading?: boolean; unit?: string; temperatureUnit?: string; timeZone?: string; timeFormat?: string }>()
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
    // Chart axis, zoom labels, and tooltips all use the same selected hour cycle.
    return new Intl.DateTimeFormat(undefined, {
      timeZone: props.timeZone || 'UTC', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
      hourCycle: props.timeFormat === '24h' ? 'h23' : 'h12',
    }).format(timestamp)
  } catch {
    return new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', hourCycle: props.timeFormat === '24h' ? 'h23' : 'h12' }).format(timestamp)
  }
}
function formatTooltip(params: unknown, unit: string) {
  const list = Array.isArray(params) ? params : [params]
  const point = list.find((candidate) =>
    (candidate as { seriesName?: string } | undefined)?.seriesName === 'Average'
  ) as { value?: unknown; axisValue?: unknown } | undefined
  if (!point) return ''
  const tuple = Array.isArray(point.value) ? point.value : undefined
  const timestamp = tuple?.[0] ?? point.axisValue
  const value = Number(tuple?.[1] ?? point.value)
  if (!Number.isFinite(value)) return ''
  const safeUnit = unit.replace(/[&<>"']/g, (character) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[character] || character)
  const timeSemantics = tuple?.[6]
  const minimum = Number(tuple?.[2])
  const maximum = Number(tuple?.[3])
  const intervalStart = tuple?.[4]
  const intervalEnd = tuple?.[5]
  if (timeSemantics === 'interval_average') {
    return `${formatChartTime(intervalStart)} – ${formatChartTime(intervalEnd)}<br />Interval average: ${value.toFixed(2)}${safeUnit ? ` ${safeUnit}` : ''}<br />Range: ${displayedValue(minimum).toFixed(2)} to ${displayedValue(maximum).toFixed(2)}${safeUnit ? ` ${safeUnit}` : ''}`
  }
  if (timeSemantics === 'interval_last_sample') {
    return `${formatChartTime(intervalStart)} – ${formatChartTime(intervalEnd)}<br />Last retained counter value: ${value.toFixed(0)}${safeUnit ? ` ${safeUnit}` : ''}<br />Exact sample time within this interval is unavailable.`
  }
  if (timeSemantics === 'last_sample' && intervalStart !== intervalEnd) {
    return `Bucket coverage: ${formatChartTime(intervalStart)} – ${formatChartTime(intervalEnd)}<br />Last valid sample: ${formatChartTime(timestamp)}<br />Value: ${value.toFixed(0)}${safeUnit ? ` ${safeUnit}` : ''}`
  }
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
    .map((item) => {
      if (item.status === 'gap') return [item.captured_at_utc, null, null, null, null, null, null]
      return [
        item.captured_at_utc,
        displayedValue(item.decoded_numeric),
        displayedValue(item.minimum_numeric ?? item.decoded_numeric),
        displayedValue(item.maximum_numeric ?? item.decoded_numeric),
        item.source_start_utc || item.captured_at_utc,
        item.source_end_utc || item.captured_at_utc,
        item.time_semantics || 'sample',
      ]
    })
  const lowerRangeData = data.map((point) => [point[0], point[2]])
  const rangeSpanData = data.map((point) => [
    point[0],
    point[2] === null || point[3] === null ? null : Number(point[3]) - Number(point[2]),
  ])
  chart.setOption({
    animation: false,
    backgroundColor: '#edf0f1',
    grid: { left: 62, right: 24, top: 40, bottom: 70, containLabel: true },
    tooltip: { trigger: 'axis', formatter: (params: unknown) => formatTooltip(params, unit || ''), axisPointer: { type: 'line', lineStyle: { color: '#778187', width: 1 } }, backgroundColor: '#f5f6f6', borderColor: '#aeb8bd', borderWidth: 1, textStyle: { color: '#252b2e' } },
    xAxis: { type: 'time', boundaryGap: false, axisLine: { lineStyle: { color: '#778187' } }, axisTick: { lineStyle: { color: '#778187' } }, axisLabel: { color: '#5e696e', hideOverlap: true, formatter: (value: string | number) => formatChartTime(value) }, splitLine: { show: false } },
    yAxis: { type: 'value', scale: true, name: unit || '', nameTextStyle: { color: '#5e696e' }, axisLine: { show: true, lineStyle: { color: '#778187' } }, axisLabel: { color: '#5e696e' }, splitLine: { lineStyle: { color: '#d6dcde' } } },
    dataZoom: [{ type: 'inside', filterMode: 'none' }, { type: 'slider', height: 16, bottom: 18, labelFormatter: (value: number) => formatChartTime(value), borderColor: '#aeb8bd', backgroundColor: '#e1e6e8', fillerColor: '#c5d2d6', handleStyle: { color: '#2f6474' }, textStyle: { color: '#5e696e' } }],
    series: [
      { name: 'Range minimum', type: 'line', data: lowerRangeData, stack: 'trend-range', showSymbol: false, lineStyle: { opacity: 0 }, areaStyle: { opacity: 0 }, emphasis: { disabled: true }, tooltip: { show: false } },
      { name: 'Minimum to maximum range', type: 'line', data: rangeSpanData, stack: 'trend-range', showSymbol: false, lineStyle: { opacity: 0 }, areaStyle: { color: 'rgba(47, 100, 116, 0.20)' }, emphasis: { disabled: true }, tooltip: { show: false } },
      { name: 'Average', type: 'line', data, encode: { x: 0, y: 1 }, showSymbol: false, smooth: false, connectNulls: false, lineStyle: { color: '#2f6474', width: 2 }, itemStyle: { color: '#2f6474' }, emphasis: { focus: 'series' } },
    ],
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
watch(() => [props.observations, props.unit, props.temperatureUnit, props.timeZone, props.timeFormat], renderChart, { deep: true })
onBeforeUnmount(() => { window.removeEventListener('resize', resize); resizeObserver?.disconnect(); chart?.dispose(); chart = null })
</script>
<template><div ref="host" class="trend-chart"><div v-if="!observations.length" class="empty">{{ loading ? 'Loading trend…' : 'No recorded history for this register yet.' }}</div></div></template>
