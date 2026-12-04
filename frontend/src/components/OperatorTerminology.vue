<script setup lang="ts">
import { ref, watch } from 'vue'
import { api } from '../api'

const props = defineProps<{ labels: Record<string, string> }>()
const emit = defineEmits<{ saved: [labels: Record<string, string>] }>()
const saving = ref(false)
const message = ref('')
const labels = ref({ ...props.labels })
const items = [
  ['discharge', 'Package discharge pressure'], ['sump', 'Sump pressure'], ['oil', 'Oil pressure'],
  ['network', 'Network pressure'], ['temperature', 'Discharge temperature'], ['power', 'Package power'],
  ['current', 'Package current'], ['delivery', 'Delivery percentage'], ['airflow', 'Air delivery'],
] as const

watch(() => props.labels, (value) => { labels.value = { ...value } }, { deep: true })

async function save() {
  saving.value = true
  message.value = ''
  try {
    const result = await api<{ labels: Record<string, string> }>('/api/operator-labels', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ labels: labels.value }),
    })
    labels.value = { ...labels.value, ...result.labels }
    emit('saved', labels.value)
    message.value = 'Saved to SQLite.'
  } catch (error) { message.value = String(error) }
  finally { saving.value = false }
}
</script>

<template>
<section class="card terminology-card">
  <h2>Operator terminology</h2>
  <p class="muted">These labels are stored in SQLite and apply to this SullairLink installation.</p>
  <div class="form-grid">
    <label v-for="item in items" :key="item[0]">{{ item[1] }}
      <input v-model="labels[item[0]]" type="text">
    </label>
  </div>
  <button @click="save" :disabled="saving">{{ saving ? 'Saving…' : 'Save operator terminology' }}</button>
  <span v-if="message" class="muted">{{ message }}</span>
</section>
</template>
