import { computed, onBeforeUnmount, ref, watch, type ComputedRef } from 'vue'
import { api, type SoftwareUpdateStatus } from '../api'

export function useSoftwareUpdates(pageVisible: ComputedRef<boolean>) {
  const updateStatus = ref<SoftwareUpdateStatus>({ state: 'idle' })
  const autoInstallSaving = ref(false)
  const updatePreferenceMessage = ref('')
  const checkIntervalInput = ref(15)
  const checkIntervalDirty = ref(false)
  const checkIntervalSaving = ref(false)
  const updateBusy = computed(() => ['checking', 'updating', 'restarting'].includes(updateStatus.value.state || ''))

  let updatePollTimer: number | undefined
  let updateStatusRefreshTimer: number | undefined
  let reloadAfterUpdate = false

  async function loadUpdateStatus() {
    try {
      updateStatus.value = await api<SoftwareUpdateStatus>('/api/update')
      if (!checkIntervalDirty.value) checkIntervalInput.value = updateStatus.value.check_interval_minutes || 15
      if (updateBusy.value) startUpdatePolling()
    } catch (error) {
      updateStatus.value = { state: 'error', supported: false, message: String(error) }
    }
  }

  async function saveCheckInterval() {
    const minutes = checkIntervalInput.value
    if (!Number.isInteger(minutes) || minutes < 1 || minutes > 1440) {
      updatePreferenceMessage.value = 'Enter a whole number from 1 to 1440 minutes.'
      return
    }
    checkIntervalSaving.value = true
    updatePreferenceMessage.value = ''
    try {
      updateStatus.value = await api<SoftwareUpdateStatus>('/api/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ check_interval_minutes: minutes }),
      })
      checkIntervalInput.value = updateStatus.value.check_interval_minutes || minutes
      checkIntervalDirty.value = false
      updatePreferenceMessage.value = `Update check interval saved: every ${checkIntervalInput.value} minute${checkIntervalInput.value === 1 ? '' : 's'}.`
    } catch (error) {
      updatePreferenceMessage.value = `Could not save update interval: ${String(error)}`
    } finally {
      checkIntervalSaving.value = false
    }
  }

  function startUpdateStatusRefresh() {
    if (updateStatusRefreshTimer !== undefined) return
    updateStatusRefreshTimer = window.setInterval(() => {
      if (pageVisible.value && !updateBusy.value) void loadUpdateStatus()
    }, 60_000)
  }

  function stopUpdateStatusRefresh() {
    if (updateStatusRefreshTimer !== undefined) window.clearInterval(updateStatusRefreshTimer)
    updateStatusRefreshTimer = undefined
  }

  function startUpdatePolling() {
    if (updatePollTimer !== undefined) return
    updatePollTimer = window.setInterval(async () => {
      try {
        updateStatus.value = await api<SoftwareUpdateStatus>('/api/update')
        if (reloadAfterUpdate && updateStatus.value.state === 'complete') {
          reloadAfterUpdate = false
          window.setTimeout(() => window.location.reload(), 500)
          return
        }
        if (reloadAfterUpdate && updateStatus.value.state === 'error') reloadAfterUpdate = false
        if (!updateBusy.value && updatePollTimer !== undefined) {
          window.clearInterval(updatePollTimer)
          updatePollTimer = undefined
        }
      } catch {
        // Keep the last progress message visible while systemd restarts the service.
      }
    }, 1500)
  }

  async function requestSoftwareUpdate(action: 'check' | 'install') {
    updateStatus.value = { ...updateStatus.value, state: action === 'check' ? 'checking' : 'updating', message: action === 'check' ? 'Checking GitHub for updates…' : 'Preparing installation…', detail: '' }
    try {
      updateStatus.value = await api<SoftwareUpdateStatus>('/api/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action }),
      })
      reloadAfterUpdate = action === 'install' && ['updating', 'restarting'].includes(updateStatus.value.state || '')
      if (updateBusy.value) startUpdatePolling()
    } catch (error) {
      updateStatus.value = { ...updateStatus.value, state: 'error', message: action === 'check' ? 'Could not check for updates.' : 'Could not start update.', detail: String(error) }
    }
  }

  function checkForUpdates() { return requestSoftwareUpdate('check') }

  function installSoftwareUpdate() {
    if (!window.confirm('Install this version and restart SullairLink? Live monitoring will pause briefly. This update does not write to the compressor.')) return
    return requestSoftwareUpdate('install')
  }

  async function handleAutoInstallChange(event: Event) {
    const input = event.target as HTMLInputElement
    const enabled = input.checked
    if (enabled && !window.confirm('Enable automatic installation? When a check finds an update, SullairLink will install it and restart. Live monitoring will pause briefly. No commands will be sent to the compressor.')) {
      input.checked = !!updateStatus.value.auto_install_enabled
      return
    }
    autoInstallSaving.value = true
    updatePreferenceMessage.value = ''
    try {
      updateStatus.value = await api<SoftwareUpdateStatus>('/api/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ auto_install_enabled: enabled }),
      })
      updatePreferenceMessage.value = enabled ? 'Automatic installation is enabled.' : 'Automatic installation is disabled.'
    } catch (error) {
      updatePreferenceMessage.value = `Could not save automatic installation preference: ${String(error)}`
    } finally {
      autoInstallSaving.value = false
    }
  }

  watch(pageVisible, (visible) => {
    if (visible) {
      void loadUpdateStatus()
      startUpdateStatusRefresh()
    } else {
      stopUpdateStatusRefresh()
    }
  }, { immediate: true })

  onBeforeUnmount(() => {
    if (updatePollTimer !== undefined) window.clearInterval(updatePollTimer)
    stopUpdateStatusRefresh()
  })

  return {
    updateStatus, updateBusy, autoInstallSaving, updatePreferenceMessage,
    checkIntervalInput, checkIntervalDirty, checkIntervalSaving,
    loadUpdateStatus, saveCheckInterval, checkForUpdates, installSoftwareUpdate,
    handleAutoInstallChange,
  }
}
