<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, type DeliveryStatus } from '../api'

const props = defineProps<{ delivery: DeliveryStatus }>()
const emit = defineEmits<{ saved: [value: DeliveryStatus] }>()

const form = ref({
  enabled: false,
  url: '',
  http_method: 'POST',
  auth_mode: 'none',
  api_key_header: 'X-API-Key',
  timeout_seconds: 10,
  interval_seconds: 30,
  batch_size: 20,
  verify_tls: true,
  bearer_token: '',
  api_key: '',
})
const initialized = ref(false)
const dirty = ref(false)
const saving = ref(false)
const message = ref('')
let legacySummary: HTMLElement | null = null

function hideLegacySummary() {
  legacySummary = Array.from(document.querySelectorAll<HTMLElement>('.main > section'))
    .find((section) => section.querySelector('.status-value')) || null
  if (legacySummary) legacySummary.style.display = 'none'
}

function restoreLegacySummary() {
  if (legacySummary) legacySummary.style.display = ''
  legacySummary = null
}

function sync() {
  form.value = {
    enabled: !!props.delivery.enabled,
    url: props.delivery.url || '',
    http_method: props.delivery.http_method || 'POST',
    auth_mode: props.delivery.auth_mode || 'none',
    api_key_header: props.delivery.api_key_header || 'X-API-Key',
    timeout_seconds: props.delivery.timeout_seconds ?? 10,
    interval_seconds: props.delivery.interval_seconds ?? 30,
    batch_size: props.delivery.batch_size ?? 20,
    verify_tls: props.delivery.verify_tls !== false,
    bearer_token: '',
    api_key: '',
  }
  initialized.value = true
  dirty.value = false
}

watch(() => props.delivery, (value) => {
  if (!initialized.value || (!dirty.value && value.payload_schema)) sync()
}, { immediate: true, deep: true })

onMounted(hideLegacySummary)
onBeforeUnmount(restoreLegacySummary)

async function save() {
  saving.value = true
  message.value = ''
  try {
    const result = await api<DeliveryStatus>('/api/delivery', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(form.value),
    })
    form.value.bearer_token = ''
    form.value.api_key = ''
    dirty.value = false
    message.value = 'Saved locally on the Pi. The running exporter has been updated.'
    emit('saved', result)
  } catch (error) {
    message.value = String(error)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="card delivery-editor">
    <div class="eyebrow">Pi-local configuration</div>
    <h2>Configure remote delivery</h2>
    <p class="muted">Enter the receiving API settings here. Non-secret settings are saved in the Pi's local SQLite database. Credentials are protected by Pi file permissions and never returned to the browser.</p>
    <form @submit.prevent="save" @input="dirty = true">
      <div class="delivery-option"><label class="switch"><span><strong>Enable remote export</strong><small>Queue completed telemetry locally and send it to the configured API.</small></span><input v-model="form.enabled" type="checkbox"></label></div>
      <div class="form-grid">
        <label>Endpoint URL<input v-model.trim="form.url" type="url" placeholder="https://example.com/telemetry" autocomplete="off"></label>
        <label>HTTP method<select v-model="form.http_method"><option value="POST">POST (recommended)</option><option value="PUT">PUT</option><option value="PATCH">PATCH</option></select></label>
        <label>Authentication<select v-model="form.auth_mode"><option value="none">None</option><option value="bearer">Bearer token</option><option value="api_key">API key</option></select></label>
        <label v-if="form.auth_mode === 'bearer'">Bearer token<input v-model="form.bearer_token" type="password" placeholder="Leave blank to keep current token" autocomplete="new-password"></label>
        <label v-if="form.auth_mode === 'api_key'">API key<input v-model="form.api_key" type="password" placeholder="Leave blank to keep current key" autocomplete="new-password"></label>
        <label v-if="form.auth_mode === 'api_key'">API-key header<input v-model.trim="form.api_key_header" type="text" placeholder="X-API-Key" autocomplete="off"></label>
        <label>Request timeout (seconds)<input v-model.number="form.timeout_seconds" type="number" min="1" max="120" step="1"></label>
        <label>Retry interval (seconds)<input v-model.number="form.interval_seconds" type="number" min="5" max="3600" step="1"></label>
        <label>Batch size<input v-model.number="form.batch_size" type="number" min="1" max="500" step="1"></label>
      </div>
      <div class="delivery-option"><label class="switch"><span><strong>Verify TLS certificates</strong><small>Validate the receiving server certificate when the endpoint uses HTTPS. Keep this enabled unless you have a specific trusted-network exception.</small></span><input v-model="form.verify_tls" type="checkbox"></label></div>
      <button type="submit" :disabled="saving">{{ saving ? 'Saving…' : 'Save delivery settings' }}</button>
      <div v-if="message" class="notice">{{ message }}</div>
      <p class="muted">The dashboard is currently served over HTTP. Only enter credentials while connected to a trusted network.</p>
    </form>
  </div>
</template>

<style>
.delivery-editor { width: 100%; margin-top: 0; }
.delivery-editor h2 { margin-top: 8px; }
.delivery-editor form { display: grid; gap: 16px; }
.delivery-editor .form-grid { margin: 0; }
.delivery-editor .switch { align-items: flex-start; }
.delivery-editor .switch > span { display: grid; gap: 4px; }
.delivery-editor .switch small { color: var(--muted); font-size: 12px; font-weight: 400; line-height: 1.4; max-width: 720px; }
.delivery-editor .delivery-option { padding: 12px 14px; border: 1px solid var(--line); border-radius: 4px; background: #edf0f1; }
.delivery-editor button { justify-self: start; }
</style>
