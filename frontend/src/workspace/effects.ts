import { watch, onUnmounted } from 'vue'
import type { WorkspaceState } from './state'
import type { WorkspaceActions } from './actions'

export function installWorkspaceEffects(state: WorkspaceState, actions: WorkspaceActions) {
  const {
    pendingDownload,
    torrentFilesController,
    torrentFiles,
    torrentFilesExpanded,
    torrentFilesLoading,
    torrentFilesError,
    collapsedTorrentDirectories,
    fileDetailDialog,
    fileDetailRequestId,
    fileDetailLoading,
    fileDetailError,
    fileDetail,
    activePage,
    settingsTab,
    downloadableTaskIds,
    systemTasksDialog,
    selectedSystemTaskIds,
    searchSiteFilter,
    searchPage,
    searchResultView,
    displayedSearchResults,
    logTimer,
    downloadTimer,
    artistBuildTimer,
    directoryMonitorStatusTimer,
    metadataSearchStream
  } = state
  watch(
    pendingDownload,
    () => {
      torrentFilesController.value?.abort()
      torrentFilesController.value = null
      torrentFiles.value = null
      torrentFilesExpanded.value = false
      torrentFilesLoading.value = false
      torrentFilesError.value = ''
      collapsedTorrentDirectories.value.clear()
    },
    { flush: 'sync' }
  )

  watch(fileDetailDialog, (open) => {
    if (open) return
    fileDetailRequestId.value += 1
    fileDetailLoading.value = false
    fileDetailError.value = ''
    fileDetail.value = null
  })

  watch(activePage, () => {
    actions.syncPagePolling()
  })

  watch(
    () => state.playlistTracksDialog.value || (
      activePage.value === 'playlists' && state.playlists.value.some((p) => p.status === 'downloading')
    ),
    (active, _, onCleanup) => {
      if (!active) return
      let pending = false
      const timer = window.setInterval(async () => {
        if (document.hidden || pending) return
        pending = true
        try {
          await actions.loadPlaylists(true)
        } finally {
          pending = false
        }
      }, 5000)
      onCleanup(() => window.clearInterval(timer))
    }
  )

  watch(settingsTab, () => {
    actions.syncPagePolling()
  })

  watch(downloadableTaskIds, () => {
    actions.syncSelectedDownloadIds()
  })

  watch(systemTasksDialog, (open) => {
    if (open) {
      actions.startSystemTaskPolling()
      return
    }
    actions.stopSystemTaskPolling()
    selectedSystemTaskIds.value = []
  })

  watch(searchSiteFilter, () => {
    searchPage.value = 1
  })

  watch(searchResultView, () => {
    searchPage.value = 1
    if (
      searchSiteFilter.value &&
      !displayedSearchResults.value.some((item) => item.source === searchSiteFilter.value)
    ) {
      searchSiteFilter.value = ''
    }
  })

  onUnmounted(() => {
    window.clearInterval(logTimer.value)
    window.clearInterval(downloadTimer.value)
    window.clearInterval(artistBuildTimer.value)
    window.clearInterval(directoryMonitorStatusTimer.value)
    actions.stopSystemTaskPolling()
    metadataSearchStream.value?.close()
    torrentFilesController.value?.abort()
  })
}
