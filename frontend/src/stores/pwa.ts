import { computed, onScopeDispose, ref, shallowRef } from 'vue'
import { defineStore } from 'pinia'

interface InstallPromptEvent extends Event {
  prompt(): Promise<void>
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>
}

const updateCheckInterval = 60_000

function getWorkerBuildId(worker: ServiceWorker): Promise<string | undefined> {
  return new Promise((resolve) => {
    const { port1, port2 } = new MessageChannel()
    const finish = (buildId?: string) => {
      window.clearTimeout(timeout)
      port1.close()
      resolve(buildId)
    }
    const timeout = window.setTimeout(() => finish(), 2000)
    port1.onmessage = ({ data }) => finish(typeof data === 'string' ? data : undefined)
    try {
      worker.postMessage({ type: 'GET_BUILD_ID' }, [port2])
    } catch {
      port2.close()
      finish()
    }
  })
}

export const usePwaStore = defineStore('pwa', () => {
  const online = ref(navigator.onLine)
  const installPrompt = shallowRef<InstallPromptEvent>()
  const installed = ref(
    window.matchMedia('(display-mode: standalone)').matches ||
      Boolean((navigator as Navigator & { standalone?: boolean }).standalone)
  )
  const installing = ref(false)
  const updateReady = ref(false)
  const showUpdate = ref(false)
  const updating = ref(false)
  const updateError = ref('')
  const canInstall = computed(() => Boolean(installPrompt.value) && !installed.value)
  const listeners = new AbortController()
  let initialized = false
  let registration: ServiceWorkerRegistration | undefined
  let checkingForUpdate = false
  const supported = import.meta.env.PROD && window.isSecureContext && 'serviceWorker' in navigator
  let controlled = Boolean(navigator.serviceWorker?.controller)
  let lastUpdateCheck = 0
  let updateTimer: number | undefined
  let reloadTimer: number | undefined

  function offerUpdate() {
    if (updateReady.value) return
    updateReady.value = true
    showUpdate.value = true
  }

  function clearUpdate() {
    updateReady.value = false
    showUpdate.value = false
    updateError.value = ''
  }

  async function syncWaitingUpdate() {
    const worker = registration?.waiting
    if (!worker || registration?.installing) return
    const buildId = await getWorkerBuildId(worker)
    if (registration?.waiting !== worker || registration.installing || listeners.signal.aborted) return
    if (buildId === __APP_BUILD_ID__) {
      clearUpdate()
      worker.postMessage({ type: 'SKIP_WAITING' })
    } else {
      offerUpdate()
    }
  }

  function scheduleUpdateCheck(delay: number) {
    window.clearTimeout(updateTimer)
    updateTimer = window.setTimeout(() => void checkForUpdate(), delay)
  }

  async function checkForUpdate() {
    if (!supported || !online.value || document.hidden || checkingForUpdate) return
    const elapsed = Date.now() - lastUpdateCheck
    if (elapsed < updateCheckInterval) {
      scheduleUpdateCheck(updateCheckInterval - elapsed)
      return
    }
    lastUpdateCheck = Date.now()
    checkingForUpdate = true
    try {
      if (!registration) {
        registration = await navigator.serviceWorker.getRegistration('/')
        if (!registration) {
          registration = await navigator.serviceWorker.register('/sw.js', {
            scope: '/',
            updateViaCache: 'none'
          })
        }
        registration.addEventListener('updatefound', observeInstalling, { signal: listeners.signal })
        observeInstalling()
      }
      if (registration.active?.state === 'activated' && !registration.installing && !registration.waiting) {
        await registration.update()
      }
      await syncWaitingUpdate()
    } catch (error) {
      if (!registration) console.warn('应用离线缓存暂不可用', error)
    } finally {
      checkingForUpdate = false
      if (!listeners.signal.aborted) scheduleUpdateCheck(updateCheckInterval)
    }
  }

  function observeInstalling() {
    const worker = registration?.installing
    worker?.addEventListener(
      'statechange',
      () => {
        if (worker.state === 'installed' && registration?.waiting === worker) void syncWaitingUpdate()
      },
      { signal: listeners.signal }
    )
  }

  function initialize() {
    if (initialized) return
    initialized = true
    const options = { signal: listeners.signal }
    window.addEventListener('online', () => {
      online.value = true
      lastUpdateCheck = 0
      void checkForUpdate()
    }, options)
    window.addEventListener('offline', () => {
      online.value = false
    }, options)
    window.addEventListener('beforeinstallprompt', (event) => {
      event.preventDefault()
      installPrompt.value = event as InstallPromptEvent
    }, options)
    window.addEventListener('appinstalled', () => {
      installed.value = true
      installPrompt.value = undefined
    }, options)
    if (!supported) return
    navigator.serviceWorker.addEventListener('controllerchange', async () => {
      const worker = navigator.serviceWorker.controller
      const wasControlled = controlled
      controlled = Boolean(worker)
      if (updating.value) {
        window.location.reload()
      } else if (worker && wasControlled) {
        const buildId = await getWorkerBuildId(worker)
        if (navigator.serviceWorker.controller !== worker || listeners.signal.aborted) return
        if (buildId === __APP_BUILD_ID__) {
          clearUpdate()
        } else {
          offerUpdate()
        }
      }
    }, options)
    document.addEventListener('visibilitychange', () => void checkForUpdate(), options)
    window.addEventListener('focus', () => void checkForUpdate(), options)
    window.addEventListener('pageshow', (event) => {
      if (event.persisted) void checkForUpdate()
    }, options)
    const schedule = () => {
      if (updateTimer === undefined) scheduleUpdateCheck(2000)
    }
    if (document.readyState === 'complete') schedule()
    else window.addEventListener('load', schedule, { ...options, once: true })
  }

  async function install() {
    const prompt = installPrompt.value
    if (!prompt || installing.value) return
    installing.value = true
    try {
      await prompt.prompt()
      await prompt.userChoice
    } catch (error) {
      console.warn('无法打开应用安装提示', error)
    } finally {
      installPrompt.value = undefined
      installing.value = false
    }
  }

  function applyUpdate() {
    if (updating.value) return
    updateError.value = ''
    updating.value = true
    if (!registration?.waiting) {
      window.location.reload()
      return
    }
    registration.waiting.postMessage({ type: 'SKIP_WAITING' })
    reloadTimer = window.setTimeout(() => {
      updating.value = false
      updateError.value = '更新尚未完成，请稍后重试。'
    }, 15_000)
  }

  onScopeDispose(() => {
    listeners.abort()
    window.clearTimeout(reloadTimer)
    window.clearTimeout(updateTimer)
  })

  return {
    online,
    canInstall,
    installing,
    installed,
    updateReady,
    showUpdate,
    updating,
    updateError,
    initialize,
    install,
    applyUpdate
  }
})
