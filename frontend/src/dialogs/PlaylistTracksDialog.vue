<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useWorkspace } from '../workspace'
import ScrollableTable from '../components/ScrollableTable.vue'
import TruncatedTableCell from '../components/TruncatedTableCell.vue'

const {
  selectedPlaylist,
  playlistTracks,
  playlistTrackTitleQuery,
  playlistTrackArtistQuery,
  playlistTrackDownloadStatus,
  playlistTrackLibraryStatus,
  playlistTrackPage,
  playlistTrackPageSize,
  playlistTrackTotal,
  locatedPlaylistTrackId,
  playlistTracksDialog,
  playlistTrackLoading,
  playlistPageDownloading,
  isPlaylistDownloading,
  resetPlaylistDownload,
  playlistTrackDownloadStatusOptions,
  playlistTrackLibraryStatusOptions,
  playlistTrackPageLength,
  downloadablePlaylistTracks,
  viewPlaylist,
  loadPlaylistTracks,
  applyPlaylistTrackFilters,
  openPlaylistAddDialog,
  openPlaylistTrackEditDialog,
  isPlaylistTrackDownloading,
  canStartPlaylistTrackDownload,
  playlistTrackActionIcon,
  playlistTrackActionTitle,
  downloadPlaylistTrack,
  downloadPlaylistTrackPage,
  playlistTrackStatusText,
  playlistTrackStatusColor
} = useWorkspace()

const resetConfirmOpen = ref(false)
const resetting = ref(false)
const downloadActive = computed(() => !!selectedPlaylist.value && isPlaylistDownloading(selectedPlaylist.value))
const busyHint = '歌单正在执行下载任务，不允许重置状态。'
watch([playlistTracksDialog, () => selectedPlaylist.value?.id], () => {
  resetConfirmOpen.value = false
})

async function confirmReset() {
  if (!selectedPlaylist.value || downloadActive.value || resetting.value) return
  resetting.value = true
  try {
    await resetPlaylistDownload(selectedPlaylist.value)
  } finally {
    resetting.value = false
    resetConfirmOpen.value = false
  }
}
</script>

<template>
  <v-dialog
    v-model="playlistTracksDialog"
    max-width="1100"
    scrollable
    class="playlist-dialog"
  >
    <v-card class="playlist-dialog-card playlist-tracks-card">
      <v-card-title class="playlist-dialog-heading playlist-tracks-heading">
        <span class="playlist-tracks-title" :title="selectedPlaylist?.name">{{
          selectedPlaylist ? selectedPlaylist.name : '歌单明细'
        }}</span>
        <div class="playlist-tracks-actions">
          <v-menu>
            <template #activator="{ props }">
              <v-btn
                v-bind="props"
                prepend-icon="mdi-plus"
                color="primary"
                variant="tonal"
                size="small"
                :disabled="!selectedPlaylist"
              >
                添加
              </v-btn>
            </template>
            <v-list density="compact">
              <v-list-item
                prepend-icon="mdi-music-circle-outline"
                title="从音乐库添加"
                @click="openPlaylistAddDialog('library')"
              />
              <v-list-item
                prepend-icon="mdi-web"
                title="从网络添加"
                @click="openPlaylistAddDialog('network')"
              />
            </v-list>
          </v-menu>
          <v-btn
            prepend-icon="mdi-download-multiple"
            color="primary"
            variant="tonal"
            size="small"
            title="下载本页"
            :loading="playlistPageDownloading"
            :disabled="
              !selectedPlaylist ||
              playlistTrackLoading ||
              playlistPageDownloading ||
              !downloadablePlaylistTracks.length
            "
            @click="downloadPlaylistTrackPage"
          >
            下载本页
          </v-btn>
          <v-tooltip :text="busyHint" :disabled="!downloadActive" location="bottom">
            <template #activator="{ props }">
              <span v-bind="props" :tabindex="downloadActive ? 0 : undefined">
                <v-btn
                  variant="tonal"
                  size="small"
                  :disabled="!selectedPlaylist || downloadActive || resetting"
                  @click="resetConfirmOpen = true"
                >
                  重置下载状态
                </v-btn>
              </span>
            </template>
          </v-tooltip>
          <v-btn
            icon="mdi-refresh" color="primary"
            variant="text"
            size="small"
            title="刷新"
            :loading="playlistTrackLoading"
            :disabled="!selectedPlaylist"
            @click="selectedPlaylist && loadPlaylistTracks(selectedPlaylist)"
          />
        </div>
      </v-card-title>
      <v-card-text>
        <div class="toolbar-row dialog-filter-row">
          <v-text-field
            v-model="playlistTrackTitleQuery"
            label="歌名"
            prepend-inner-icon="mdi-magnify"
            density="compact"
            hide-details
            clearable
            @keyup.enter="applyPlaylistTrackFilters"
            @click:clear="applyPlaylistTrackFilters"
          />
          <v-text-field
            v-model="playlistTrackArtistQuery"
            label="歌手"
            prepend-inner-icon="mdi-account-music-outline"
            density="compact"
            hide-details
            clearable
            @keyup.enter="applyPlaylistTrackFilters"
            @click:clear="applyPlaylistTrackFilters"
          />
          <v-select
            v-model="playlistTrackDownloadStatus"
            :items="playlistTrackDownloadStatusOptions"
            label="下载状态"
            density="compact"
            hide-details
            @update:model-value="applyPlaylistTrackFilters"
          />
          <v-select
            v-model="playlistTrackLibraryStatus"
            :items="playlistTrackLibraryStatusOptions"
            label="在库状态"
            density="compact"
            hide-details
            @update:model-value="applyPlaylistTrackFilters"
          />
          <v-btn
            prepend-icon="mdi-magnify"
            color="primary"
            variant="flat"
            @click="applyPlaylistTrackFilters"
          >
            查询
          </v-btn>
        </div>
        <v-alert
          v-if="locatedPlaylistTrackId !== null"
          color="primary"
          variant="tonal"
          density="compact"
          class="mb-3"
        >
          <div class="d-flex align-center justify-space-between flex-wrap ga-2">
            <span>正在查看定位到的曲目</span>
            <v-btn
              variant="text"
              size="small"
              @click="selectedPlaylist && viewPlaylist(selectedPlaylist)"
            >
              显示全部曲目
            </v-btn>
          </div>
        </v-alert>
        <v-progress-linear
          v-if="playlistTrackLoading"
          indeterminate
          color="primary"
        />
        <div
          v-if="!playlistTracks.length && !playlistTrackLoading"
          class="playlist-tracks-empty"
        >
          <v-icon icon="mdi-music-note" size="32" />
          <span>{{
            locatedPlaylistTrackId === null ? '暂无歌曲' : '该曲目已不在歌单中'
          }}</span>
        </div>
        <ScrollableTable
          v-else
          class="playlist-track-table fixed-table"
          :min-width="1180"
        >
          <thead>
            <tr>
              <th class="track-position-col">#</th>
              <th class="track-title-col">歌曲</th>
              <th class="track-artist-col">艺人</th>
              <th class="track-album-col">专辑</th>
              <th class="track-error-col">错误</th>
              <th class="sticky-track-col sticky-track-library-col">音乐库</th>
              <th class="sticky-track-col sticky-track-status-col">下载状态</th>
              <th class="sticky-track-col sticky-track-download-col">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="track in playlistTracks" :key="track.id">
              <td>{{ track.position }}</td>
              <td><TruncatedTableCell :value="track.title" /></td>
              <td><TruncatedTableCell :value="track.artist || '-'" /></td>
              <td><TruncatedTableCell :value="track.album || '-'" /></td>
              <td><TruncatedTableCell :value="track.last_error || '-'" /></td>
              <td class="sticky-track-col sticky-track-library-col">
                <v-icon
                  v-if="track.exists_in_library"
                  icon="mdi-check-circle"
                  color="success"
                  size="22"
                  title="已存在"
                />
                <span v-else>-</span>
              </td>
              <td class="sticky-track-col sticky-track-status-col">
                <v-chip
                  :color="playlistTrackStatusColor(track.download_status)"
                  size="small"
                  variant="tonal"
                >
                  {{ playlistTrackStatusText(track.download_status) }}
                </v-chip>
              </td>
              <td class="sticky-track-col sticky-track-download-col">
                <v-btn
                  icon="mdi-pencil-outline"
                  color="primary"
                  variant="text"
                  size="small"
                  title="编辑"
                  @click="openPlaylistTrackEditDialog(track)"
                />
                <v-btn
                  :icon="playlistTrackActionIcon(track)"
                  color="primary"
                  variant="text"
                  size="small"
                  :title="playlistTrackActionTitle(track)"
                  :loading="isPlaylistTrackDownloading(track.id)"
                  :disabled="!canStartPlaylistTrackDownload(track)"
                  @click="downloadPlaylistTrack(track)"
                />
              </td>
            </tr>
          </tbody>
        </ScrollableTable>
        <div class="pagination-row">
          <v-select
            v-model="playlistTrackPageSize"
            :items="[20, 50, 100]"
            label="每页"
            density="compact"
            hide-details
            class="page-size-select"
            @update:model-value="applyPlaylistTrackFilters"
          />
          <v-pagination
            v-model="playlistTrackPage"
            :length="playlistTrackPageLength"
            density="comfortable"
            total-visible="7"
            @update:model-value="
              selectedPlaylist && loadPlaylistTracks(selectedPlaylist)
            "
          />
          <v-chip variant="outlined" class="mp-info-badge">共 {{ playlistTrackTotal }} 首</v-chip
          >
        </div>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" @click="playlistTracksDialog = false">关闭</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
  <v-dialog v-model="resetConfirmOpen" max-width="420" :persistent="resetting">
    <v-card title="重置下载状态">
      <v-card-text>
        重置将清空此歌单所有曲目的下载状态。音乐库中已有的曲目恢复为「已存在」，其余恢复为「待处理」。确定重置吗？
        <div v-if="downloadActive" class="mt-2">{{ busyHint }}</div>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn :disabled="resetting" @click="resetConfirmOpen = false">取消</v-btn>
        <v-btn color="error" :loading="resetting" :disabled="downloadActive" @click="confirmReset">
          确定重置
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped src="../styles/playlist-dialog.css"></style>
<style scoped>
.playlist-tracks-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.playlist-tracks-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.playlist-tracks-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.playlist-tracks-card .dialog-filter-row {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr)) auto;
}
.playlist-tracks-card .dialog-filter-row > .v-input {
  min-width: 0;
}
.playlist-track-table :deep(td) {
  height: 56px;
}
.playlist-track-table :deep(tbody tr:hover td) {
  background: #f8faff;
}
.playlist-tracks-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  min-height: 180px;
  color: var(--mp-text-muted);
  font-size: 13px;
}
@media (max-width: 800px) {
  .playlist-tracks-heading {
    flex-wrap: wrap;
  }
  .playlist-tracks-title {
    flex-basis: 100%;
  }
  .playlist-tracks-card .dialog-filter-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 600px) {
  .playlist-tracks-card .dialog-filter-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .playlist-tracks-card .dialog-filter-row > .v-btn {
    grid-column: 1 / -1;
  }
  .playlist-tracks-actions {
    gap: 6px;
  }
  .playlist-track-table :deep(.track-position-col) {
    width: 28px;
  }
  .playlist-track-table :deep(.track-title-col) {
    width: 394px;
  }
  .playlist-track-table :deep(th:first-child),
  .playlist-track-table :deep(td:first-child),
  .playlist-track-table :deep(th:nth-child(2)),
  .playlist-track-table :deep(td:nth-child(2)) {
    padding-inline: 6px;
  }
  .playlist-track-table :deep(.sticky-track-library-col) {
    width: 40px;
    right: 128px;
    padding-inline: 2px;
  }
  .playlist-track-table :deep(.sticky-track-status-col) {
    width: 64px;
    right: 64px;
    padding-inline: 2px;
  }
  .playlist-track-table :deep(.sticky-track-download-col) {
    width: 64px;
    padding-inline: 2px;
  }
  .playlist-track-table :deep(.sticky-track-download-col .v-btn) {
    width: 28px;
    height: 32px;
  }
  .playlist-track-table :deep(.v-chip) {
    padding-inline: 6px;
    font-size: 11px;
  }
  .playlist-track-table :deep(th.sticky-track-col) {
    font-size: 11px;
  }
}
</style>
