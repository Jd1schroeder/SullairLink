import { computed, onBeforeUnmount, ref, watch, type ComputedRef } from 'vue'
import { api, type SoftwareUpdateStatus } from '../api'

export function useSoftwareUpdates(pageVisible: ComputedRef<boolean>) {
  const UPDATE_STATUS_REFRESH_MS = 10_000
  const UPDATE_RELOAD_NOTICE_MS = 1_000
  const updateStatus = ref<SoftwareUpdateStatus>({ state: 'idle' })
  const updateReloading = ref(false)
  const autoInstallSaving = ref(false)
  const updatePreferenceMessage = ref('')
  const checkIntervalInput = ref(15)
  const checkIntervalDirty = ref(false)
  const checkIntervalSaving = ref(false)
  const updateBusy = computed(() => ['checking', 'updating', 'restarting'].includes(updateStatus.value.state || ''))

  let updatePollTimer: number | undefined
  let updateStatusRefreshTimer: number | undefined
  let reloadAfterUpdate = false
  let reloadScheduled = false
  let installedCommitAtLoad: string | null | undefined

  function scheduleDashboardReload() {
    if (reloadScheduled) return
    reloadScheduled = true
    updateReloading.value = true
    window.setTimeout(() => window.location.reload(), UPDATE_RELOAD_NOTICE_MS)
  }

  function observeUpdateStatus(status: SoftwareUpdateStatus) {
    updateStatus.value = status
    if (!checkIntervalDirty.value) checkIntervalInput.value = status.check_interval_minutes || 15

    const installedCommit = status.installed_version?.commit || null
    if (installedCommitAtLoad === undefined && installedCommit !== null) {
      installedCommitAtLoad = installedCommit
    } else if (
      status.state === 'complete'
      && installedCommitAtLoad !== null
      && installedCommit !== null
      && installedCommit !== installedCommitAtLoad
    ) {
      scheduleDashboardReload()
    }

    if (updateBusy.value) startUpdatePolling()
  }

  async function loadUpdateStatus() {
    try {
      observeUpdateStatus(await api<SoftwareUpdateStatus>('/api/update'))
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
      // This local snapshot detects a completed auto-update from every dashboard page.
      // The endpoint reads updater state only; it does not contact GitHub.
      void loadUpdateStatus()
    }, UPDATE_STATUS_REFRESH_MS)
  }

  function stopUpdateStatusRefresh() {
    if (updateStatusRefreshTimer !== undefined) window.clearInterval(updateStatusRefreshTimer)
    updateStatusRefreshTimer = undefined
  }

  function startUpdatePolling() {
    if (updatePollTimer !== undefined) return
    updatePollTimer = window.setInterval(async () => {
      try {
        observeUpdateStatus(await api<SoftwareUpdateStatus>('/api/update'))
        if (reloadAfterUpdate && updateStatus.value.state === 'complete') {
          reloadAfterUpdate = false
          scheduleDashboardReload()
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
    if (visible) void loadUpdateStatus()
  }, { immediate: true })

  // Keep update completion observable while the operator is on any dashboard page.
  void loadUpdateStatus()
  startUpdateStatusRefresh()

  onBeforeUnmount(() => {
    if (updatePollTimer !== undefined) window.clearInterval(updatePollTimer)
    stopUpdateStatusRefresh()
  })

  return {
    updateStatus, updateBusy, updateReloading, autoInstallSaving, updatePreferenceMessage,
    checkIntervalInput, checkIntervalDirty, checkIntervalSaving,
    loadUpdateStatus, saveCheckInterval, checkForUpdates, installSoftwareUpdate,
    handleAutoInstallChange,
  }
}
