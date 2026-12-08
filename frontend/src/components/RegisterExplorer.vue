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
const page = ref(1)
const pageSize = 50

const categories = computed(() => [...new Set(props.registers.map((item) => item.category).filter(Boolean))].sort())
const filteredRegisters = computed(() => props.registers.filter((item) => {
  const haystack = JSON.stringify(item).toLowerCase()
  return (!search.value || haystack.includes(search.value.toLowerCase())) &&
    (!category.value || item.category === category.value) &&
    (scope.value !== 'pilot' || !!item.pilot_tracking)
}))
const pageCount = computed(() => Math.max(1, Math.ceil(filteredRegisters.value.length / pageSize)))
const pilotTrackedCount = computed(() => props.registers.filter((item) => !!item.pilot_tracking).length)
const pagedRegisters = computed(() => {
  const start = (page.value - 1) * pageSize
  return filteredRegisters.value.slice(start, start + pageSize)
})

watch([search, category, scope], () => { page.value = 1 })
watch(pageCount, (count) => { page.value = Math.min(page.value, count) })

function trackingCadence(item: RegisterDefinition) {
  if (item.pilot_tracking === 'process_status') return `Process/status · ${props.fastIntervalSeconds || 30} s`
  if (item.pilot_tracking === 'counter') return `Counter · ${Math.round((props.counterIntervalSeconds || 300) / 60)} min`
  return 'Not in pilot feed'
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
        <input v-model="search" placeholder="Search name, address, metric…">
        <select v-model="scope">
          <option value="all">All catalog entries</option>
          <option value="pilot">Pilot tracked points ({{ pilotTrackedCount }})</option>
        </select>
        <select v-model="category">
          <option value="">All categories</option>
          <option v-for="item in categories" :key="item" :value="item">{{ item }}</option>
        </select>
        <span class="pill">{{ filteredRegisters.length }} definitions</span>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Register</th><th>Description</th><th>Documented / wire</th><th>Function</th>
              <th>Unit</th><th>Pilot tracking</th><th>Catalog evidence</th>
            </tr>
          </thead>
          <tbody>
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
        </table>
      </div>
      <div class="toolbar">
        <button :disabled="page <= 1" @click="page--">Previous</button>
        <span class="muted">Page {{ page }} of {{ pageCount }}</span>
        <button :disabled="page >= pageCount" @click="page++">Next</button>
        <span class="muted">Opening a row requests an on-demand, read-only preview.</span>
      </div>
    </div>
  </section>
</template>
