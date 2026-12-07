<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { DataZoomComponent, GridComponent, TooltipComponent } from 'echarts/components'
import { SVGRenderer } from 'echarts/renderers'
import type { Observation } from '../api'

echarts.use([LineChart, DataZoomComponent, GridComponent, TooltipComponent, SVGRenderer])

const props = defineProps<{ observations: Observation[]; unit?: string; temperatureUnit?: string }>()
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

function renderChart() {
  if (!host.value) return
  if (!props.observations.length) { chart?.clear(); return }
  if (!host.value.clientWidth || !host.value.clientHeight) return
  chart ??= echarts.init(host.value, undefined, { renderer: 'svg' })
  const unit = displayedUnit()
  const data = props.observations.filter((item) => item.decoded_numeric !== null && item.decoded_numeric !== undefined).slice().reverse().map((item) => [item.captured_at_utc, displayedValue(item.decoded_numeric)])
  chart.setOption({
    animation: false,
    backgroundColor: '#edf0f1',
    grid: { left: 62, right: 24, top: 24, bottom: 70, containLabel: true },
    tooltip: { trigger: 'axis', axisPointer: { type: 'line', lineStyle: { color: '#778187', width: 1 } }, backgroundColor: '#f5f6f6', borderColor: '#aeb8bd', borderWidth: 1, textStyle: { color: '#252b2e' }, valueFormatter: (value: unknown) => `${Number(value).toFixed(2)}${unit ? ` ${unit}` : ''}` },
    xAxis: { type: 'time', boundaryGap: false, axisLine: { lineStyle: { color: '#778187' } }, axisTick: { lineStyle: { color: '#778187' } }, axisLabel: { color: '#5e696e', hideOverlap: true }, splitLine: { show: false } },
    yAxis: { type: 'value', scale: true, name: unit || '', nameTextStyle: { color: '#5e696e' }, axisLine: { show: true, lineStyle: { color: '#778187' } }, axisLabel: { color: '#5e696e' }, splitLine: { lineStyle: { color: '#d6dcde' } } },
    dataZoom: [{ type: 'inside', filterMode: 'none' }, { type: 'slider', height: 16, bottom: 18, borderColor: '#aeb8bd', backgroundColor: '#e1e6e8', fillerColor: '#c5d2d6', handleStyle: { color: '#2f6474' }, textStyle: { color: '#5e696e' } }],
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
watch(() => [props.observations, props.unit, props.temperatureUnit], renderChart, { deep: true })
onBeforeUnmount(() => { window.removeEventListener('resize', resize); resizeObserver?.disconnect(); chart?.dispose(); chart = null })
</script>
<template><div ref="host" class="trend-chart"><div v-if="!observations.length" class="empty">No recorded history for this register yet.</div></div></template>
