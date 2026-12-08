<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { RegisterDefinition } from '../api'

const props = defineProps<{
  registers: RegisterDefinition[]
  fastIntervalSeconds?: number
  counterIntervalSeconds?: number
}>()

const emit = defineEmits<{
  select: [register: RegisterDefinition]
}>()

const search = ref('')
const category = ref('')
const scope = ref('all')
type SortKey = 'key' | 'description' | 'address' | 'function' | 'unit' | 'tracking' | 'evidence'
const sortBy = ref<SortKey>('description')
const sortDirection = ref<'asc' | 'desc'>('asc')
const page = ref(1)
const pageSize = 50

const categories = computed(() => [...new Set(props.registers.map((item) => item.category).filter(Boolean))].sort())
const sortLabels: Record<SortKey, string> = {
  key: 'Register', description: 'Description', address: 'Documented / wire address',
  function: 'Function', unit: 'Unit', tracking: 'Pilot tracking', evidence: 'Catalog evidence',
}
const columns: Array<{ key: SortKey; label: string }> = [
  { key: 'key', label: 'Register' }, { key: 'description', label: 'Description' },
  { key: 'address', label: 'Documented / wire' }, { key: 'function', label: 'Function' },
  { key: 'unit', label: 'Unit' }, { key: 'tracking', label: 'Pilot tracking' },
  { key: 'evidence', label: 'Catalog evidence' },
]
const filteredRegisters = computed(() => props.registers.filter((item) => {
  const haystack = JSON.stringify(item).toLowerCase()
  return (!search.value || haystack.includes(search.value.toLowerCase())) &&
    (!category.value || item.category === category.value) &&
    (scope.value !== 'pilot' || !!item.pilot_tracking)
}).sort((left, right) => {
  const getValue = (item: RegisterDefinition): string => {
    switch (sortBy.value) {
      case 'key': return item.key
      case 'description': return item.description || item.key
      case 'address': return String(item.documented_address ?? item.address ?? '')
      case 'function': return String(item.function_code ?? '')
      case 'unit': return item.unit || ''
      case 'tracking': return trackingCadence(item)
      case 'evidence': return item.implementation_status || 'provisional'
    }
  }
  return getValue(left).localeCompare(getValue(right), undefined, { numeric: true, sensitivity: 'base' }) * (sortDirection.value === 'asc' ? 1 : -1)
}))
const pageCount = computed(() => Math.max(1, Math.ceil(filteredRegisters.value.length / pageSize)))
const pilotTrackedCount = computed(() => props.registers.filter((item) => !!item.pilot_tracking).length)
const pagedRegisters = computed(() => {
  const start = (page.value - 1) * pageSize
  return filteredRegisters.value.slice(start, start + pageSize)
})

watch([search, category, scope, sortBy, sortDirection], () => { page.value = 1 })
watch(pageCount, (count) => { page.value = Math.min(page.value, count) })

function trackingCadence(item: RegisterDefinition) {
  if (item.pilot_tracking === 'process_status') return `Process/status · ${props.fastIntervalSeconds || 30} s`
  if (item.pilot_tracking === 'counter') return `Counter · ${Math.round((props.counterIntervalSeconds || 300) / 60)} min`
  return 'Not in pilot feed'
}
function sortByColumn(key: SortKey) {
  if (sortBy.value === key) sortDirection.value = sortDirection.value === 'asc' ? 'desc' : 'asc'
  else { sortBy.value = key; sortDirection.value = 'asc' }
}
function columnSortLabel(key: SortKey) {
  const direction = sortBy.value === key && sortDirection.value === 'asc' ? 'descending' : 'ascending'
  return `Sort by ${sortLabels[key]} ${direction}`
}
</script>

<template>
  <section aria-label="Register explorer">
    <div class="card">
      <div class="section-head">
        <div>
          <h2>Compressor data map</h2>
          <p class="muted">The full catalog is a reference. Pilot telemetry scope is declared in the collector and shown here from that selection.</p>
        </div>
      </div>
      <div class="toolbar">
        <label class="table-filter">Search<input v-model="search" type="search" placeholder="Name, address, metric" aria-label="Search compressor registers"></label>
        <label class="table-filter">Scope<select v-model="scope">
          <option value="all">All catalog entries</option>
          <option value="pilot">Pilot tracked points ({{ pilotTrackedCount }})</option>
        </select></label>
        <label class="table-filter">Category<select v-model="category">
          <option value="">All categories</option>
          <option v-for="item in categories" :key="item" :value="item">{{ item }}</option>
        </select></label>
        <button v-if="search || category || scope !== 'all'" type="button" @click="search = ''; category = ''; scope = 'all'">Clear filters</button>
        <div class="result-count" role="status" aria-live="polite" :aria-label="`${filteredRegisters.length.toLocaleString()} matching ${filteredRegisters.length === 1 ? 'definition' : 'definitions'}`">
          <strong>{{ filteredRegisters.length.toLocaleString() }}</strong>
          <span>{{ filteredRegisters.length === 1 ? 'matching definition' : 'matching definitions' }}</span>
        </div>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th v-for="column in columns" :key="column.key" :aria-sort="sortBy === column.key ? (sortDirection === 'asc' ? 'ascending' : 'descending') : undefined">
                <button type="button" class="table-sort" :aria-label="columnSortLabel(column.key)" @click="sortByColumn(column.key)">{{ column.label }}<span v-if="sortBy === column.key" class="sort-arrow" aria-hidden="true">{{ sortDirection === 'asc' ? '↑' : '↓' }}</span></button>
              </th>
            </tr>
          </thead>
          <tbody v-if="pagedRegisters.length">
            <tr v-for="item in pagedRegisters" :key="item.key" tabindex="0" :aria-label="`Open read-only preview for ${item.description || item.key}`" @click="emit('select', item)" @keydown.enter.prevent="emit('select', item)" @keydown.space.prevent="emit('select', item)">
              <td><strong>{{ item.key }}</strong></td>
              <td>{{ item.description }}</td>
              <td>{{ item.documented_address ?? item.address ?? '—' }} / {{ item.wire_address ?? '—' }}</td>
              <td>{{ item.function_code }}</td>
              <td>{{ item.unit || '—' }}</td>
              <td>{{ trackingCadence(item) }}</td>
              <td><span class="tag">{{ item.implementation_status || 'provisional' }}</span></td>
            </tr>
          </tbody>
          <tbody v-else><tr><td colspan="7" class="table-empty">No register definitions match these filters.</td></tr></tbody>
        </table>
      </div>
      <div class="toolbar">
        <button :disabled="page <= 1" @click="page--">Previous</button>
        <span class="muted" aria-live="polite">Showing {{ filteredRegisters.length ? (page - 1) * pageSize + 1 : 0 }}–{{ Math.min(page * pageSize, filteredRegisters.length) }} of {{ filteredRegisters.length }} results · Sorted by {{ sortLabels[sortBy] }} ({{ sortDirection === 'asc' ? 'ascending' : 'descending' }})</span>
        <button :disabled="page >= pageCount" @click="page++">Next</button>
        <span class="muted">Opening a row requests an on-demand, read-only preview.</span>
      </div>
    </div>
  </section>
</template>
