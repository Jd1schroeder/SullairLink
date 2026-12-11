<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight } from '@lucide/vue'
import type { RegisterDefinition } from '../api'

const props = defineProps<{
  registers: RegisterDefinition[]
  displayNames?: Record<string, string>
  fastIntervalSeconds?: number
}>()

const emit = defineEmits<{
  select: [register: RegisterDefinition]
  configureCollection: [register: RegisterDefinition]
}>()

const search = ref('')
const category = ref('')
const scope = ref('all')
type SortKey = 'key' | 'description' | 'address' | 'function' | 'unit' | 'tracking' | 'evidence'
const sortBy = ref<SortKey>('description')
const sortDirection = ref<'asc' | 'desc'>('asc')
const page = ref(1)
const pageSize = ref(10)

const categories = computed(() => [...new Set(props.registers.map((item) => item.category).filter(Boolean))].sort())
const pollableRegisters = computed(() => props.registers.filter((item) => item.collection_eligible))
const collectedRegisters = computed(() => pollableRegisters.value.filter((item) => item.collection_settings?.enabled))
const availableRegisters = computed(() => pollableRegisters.value.filter((item) => !item.collection_settings?.enabled))
const sortLabels: Record<SortKey, string> = {
  key: 'Register', description: 'Display name', address: 'Documented / wire address',
  function: 'Function', unit: 'Unit', tracking: 'Collection status', evidence: 'Catalog evidence',
}
const columns: Array<{ key: SortKey; label: string }> = [
  { key: 'key', label: 'Register' }, { key: 'description', label: 'Display name' },
  { key: 'address', label: 'Documented / wire' }, { key: 'function', label: 'Function' },
  { key: 'unit', label: 'Unit' }, { key: 'tracking', label: 'Collection' },
  { key: 'evidence', label: 'Catalog evidence' },
]
function displayName(item: RegisterDefinition) {
  // New overrides use catalog identity; the dashboard-key fallback preserves existing saved labels.
  const dashboardLabel = item.pilot_dashboard_key
    ? props.displayNames?.[item.pilot_dashboard_key]
    : undefined
  return props.displayNames?.[item.key] || dashboardLabel || item.description || item.key
}
const filteredRegisters = computed(() => props.registers.filter((item) => {
  const haystack = `${JSON.stringify(item)} ${displayName(item)}`.toLowerCase()
  const inScope = scope.value === 'pilot' ? !!item.pilot_tracking
    : scope.value === 'collected' ? !!item.collection_settings?.enabled
      : scope.value === 'available' ? !!item.collection_eligible && !item.collection_settings?.enabled
        : scope.value === 'pollable' ? !!item.collection_eligible : true
  return inScope && (!search.value || haystack.includes(search.value.toLowerCase())) &&
    (!category.value || item.category === category.value)
}).sort((left, right) => {
  const getValue = (item: RegisterDefinition): string => {
    switch (sortBy.value) {
      case 'key': return item.key
      case 'description': return displayName(item)
      case 'address': return String(item.documented_address ?? item.address ?? '')
      case 'function': return String(item.function_code ?? '')
      case 'unit': return item.unit || ''
      case 'tracking': return trackingCadence(item)
      case 'evidence': return item.implementation_status || 'provisional'
    }
  }
  return getValue(left).localeCompare(getValue(right), undefined, { numeric: true, sensitivity: 'base' }) * (sortDirection.value === 'asc' ? 1 : -1)
}))
const pageCount = computed(() => Math.max(1, Math.ceil(filteredRegisters.value.length / pageSize.value)))
const pilotTrackedCount = computed(() => props.registers.filter((item) => !!item.pilot_tracking).length)
const paginationItems = computed<Array<number | 'ellipsis'>>(() => {
  const total = pageCount.value
  if (total <= 7) return Array.from({ length: total }, (_, index) => index + 1)
  if (page.value <= 3) return [1, 2, 3, 4, 'ellipsis', total]
  if (page.value >= total - 2) return [1, 'ellipsis', total - 3, total - 2, total - 1, total]
  return [1, 'ellipsis', page.value - 1, page.value, page.value + 1, 'ellipsis', total]
})
const resultStart = computed(() => filteredRegisters.value.length ? (page.value - 1) * pageSize.value + 1 : 0)
const resultEnd = computed(() => Math.min(page.value * pageSize.value, filteredRegisters.value.length))
const pagedRegisters = computed(() => {
  const start = (page.value - 1) * pageSize.value
  return filteredRegisters.value.slice(start, start + pageSize.value)
})

watch([search, category, scope, sortBy, sortDirection], () => { page.value = 1 })
watch(pageSize, () => { page.value = 1 })
watch(pageCount, (count) => { page.value = Math.min(page.value, count) })

function trackingCadence(item: RegisterDefinition) {
  const policy = item.collection_settings
  if (!policy?.enabled) return item.collection_eligible ? 'Available · not collecting' : 'Catalog only · function unvalidated'
  const interval = policy.use_baseline
    ? props.fastIntervalSeconds || 30
    : policy.poll_interval_seconds || 30
  const saveRule = policy.save_mode === 'timer'
    ? `timer ${policy.save_interval_seconds || interval}s`
    : policy.save_mode === 'change' ? 'value change' : 'trigger'
  return `${policy.use_baseline ? 'Baseline' : 'Override'} · ${interval}s · ${saveRule}`
}
function sortByColumn(key: SortKey) {
  if (sortBy.value === key) sortDirection.value = sortDirection.value === 'asc' ? 'desc' : 'asc'
  else { sortBy.value = key; sortDirection.value = 'asc' }
}
function columnSortLabel(key: SortKey) {
  const direction = sortBy.value === key && sortDirection.value === 'asc' ? 'descending' : 'ascending'
  return `Sort by ${sortLabels[key]} ${direction}`
}
function goToPage(nextPage: number) {
  page.value = Math.min(pageCount.value, Math.max(1, nextPage))
}
</script>

<template>
  <section aria-label="Register explorer">
    <div class="card">
      <div class="section-head">
        <div>
          <h2>Compressor data map</h2>
          <p class="muted">All catalog entries are listed. Registers with a supported read function can be added; new additions start off. Collection sends read requests only.</p>
        </div>
        <button type="button" class="register-add-cta" @click="scope = 'available'">Add a register <span>{{ availableRegisters.length }}</span></button>
      </div>
      <div class="register-collection-summary" aria-live="polite">
        <span><strong>{{ collectedRegisters.length }}</strong> collecting</span>
        <span><strong>{{ availableRegisters.length }}</strong> available to add</span>
        <span><strong>{{ pollableRegisters.length }}</strong> pollable in catalog</span>
      </div>
      <div class="toolbar register-filter-toolbar">
        <label class="table-filter">Search<input v-model="search" type="search" placeholder="Name, address, metric" aria-label="Search compressor registers"></label>
        <label class="table-filter">Scope<select v-model="scope">
          <option value="available">Available to add ({{ availableRegisters.length }})</option>
          <option value="collected">Currently collecting ({{ collectedRegisters.length }})</option>
          <option value="pollable">Pollable registers ({{ pollableRegisters.length }})</option>
          <option value="all">All catalog entries ({{ registers.length }})</option>
          <option value="pilot">Pilot tracked points ({{ pilotTrackedCount }})</option>
        </select></label>
        <label class="table-filter">Category<select v-model="category">
          <option value="">All categories</option>
          <option v-for="item in categories" :key="item" :value="item">{{ item }}</option>
        </select></label>
        <button v-if="search || category || scope !== 'all'" type="button" @click="search = ''; category = ''; scope = 'all'">Clear filters</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th v-for="column in columns" :key="column.key" :aria-sort="sortBy === column.key ? (sortDirection === 'asc' ? 'ascending' : 'descending') : undefined">
                <button type="button" class="table-sort" :aria-label="columnSortLabel(column.key)" @click="sortByColumn(column.key)">{{ column.label }}<ArrowUp v-if="sortBy === column.key && sortDirection === 'asc'" class="sort-arrow" :size="14" :stroke-width="2" aria-hidden="true" /><ArrowDown v-else-if="sortBy === column.key" class="sort-arrow" :size="14" :stroke-width="2" aria-hidden="true" /></button>
              </th>
            </tr>
          </thead>
          <tbody v-if="pagedRegisters.length">
            <tr v-for="item in pagedRegisters" :key="item.key" tabindex="0" :aria-label="`Open read-only definition for ${displayName(item)}`" @click="emit('select', item)" @keydown.enter.prevent="emit('select', item)" @keydown.space.prevent="emit('select', item)">
              <td><strong>{{ item.key }}</strong></td>
              <td>{{ displayName(item) }}</td>
              <td>{{ item.documented_address ?? item.address ?? '—' }} / {{ item.wire_address ?? '—' }}</td>
              <td>{{ item.function_code }}</td>
              <td>{{ item.unit || '—' }}</td>
              <td class="register-collection-cell"><span>{{ trackingCadence(item) }}</span><button v-if="item.collection_eligible" type="button" class="register-collection-action" @click.stop="emit('configureCollection', item)">{{ item.collection_settings?.enabled ? 'Edit' : 'Add' }}</button></td>
              <td><span class="tag">{{ item.implementation_status || 'provisional' }}</span></td>
            </tr>
          </tbody>
          <tbody v-else><tr><td colspan="7" class="table-empty">No register definitions match these filters.</td></tr></tbody>
        </table>
      </div>
      <div class="table-pagination">
        <label class="rows-per-page">Rows per page<select v-model.number="pageSize" aria-label="Rows per page"><option :value="10">10</option><option :value="25">25</option><option :value="50">50</option><option :value="100">100</option></select></label>
        <nav class="pagination-controls" aria-label="Register table pages">
          <button type="button" :disabled="page <= 1" aria-label="First page" @click="goToPage(1)"><ChevronsLeft :size="15" aria-hidden="true" />First</button>
          <button type="button" :disabled="page <= 1" aria-label="Previous page" @click="goToPage(page - 1)"><ChevronLeft :size="15" aria-hidden="true" />Back</button>
          <template v-for="(item, index) in paginationItems" :key="`${item}-${index}`">
            <span v-if="item === 'ellipsis'" class="page-ellipsis" aria-hidden="true">…</span>
            <button v-else type="button" class="page-number" :class="{ current: page === item }" :aria-label="`Page ${item}`" :aria-current="page === item ? 'page' : undefined" @click="goToPage(item)">{{ item }}</button>
          </template>
          <button type="button" :disabled="page >= pageCount" aria-label="Next page" @click="goToPage(page + 1)">Next<ChevronRight :size="15" aria-hidden="true" /></button>
          <button type="button" :disabled="page >= pageCount" aria-label="Last page" @click="goToPage(pageCount)">Last<ChevronsRight :size="15" aria-hidden="true" /></button>
        </nav>
        <span class="pagination-summary" aria-live="polite">{{ resultStart }}–{{ resultEnd }} of {{ filteredRegisters.length }} results</span>
      </div>
      <p class="table-help muted">Sorted by {{ sortLabels[sortBy] }} ({{ sortDirection === 'asc' ? 'ascending' : 'descending' }}) · Opening a row requests an on-demand, read-only preview and collection settings.</p>
    </div>
  </section>
</template>
