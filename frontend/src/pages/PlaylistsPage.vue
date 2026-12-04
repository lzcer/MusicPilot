<script setup lang="ts">
import { useWorkspace } from '../workspace'

const {
  refreshData,
  playlists,
  playlistLoading,
  playlistLibrarySyncLoadingId,
  playlistStartingIds,
  playlistStoppingIds,
  isPlaylistDownloading,
  stopPlaylistDownload,
  loadPlaylists,
  openPlaylistImportDialog,
  viewPlaylist,
  syncPlaylist,
  isPlaylistSyncingToLibrary,
  openPlaylistLibrarySyncDialog,
  downloadPlaylist,
  openDeletePlaylist,
  formatOptionalTime,
  playlistPlatformLabel,
  playlistStatusText,
  playlistStatusColor
} = useWorkspace()
</script>

<template>
  <section class="page-stack playlists-page">
    <header class="playlists-heading">
      <div class="playlists-heading-title">
        <h1>歌单</h1>
        <span v-if="playlists.length || !playlistLoading">{{ playlists.length }} 个歌单</span>
      </div>
      <div class="playlists-heading-actions">
        <v-btn
          color="primary"
          prepend-icon="mdi-plus"
          @click="openPlaylistImportDialog"
        >
          新增
        </v-btn>
        <v-btn
          prepend-icon="mdi-refresh"
          color="primary"
          variant="tonal"
          :loading="playlistLoading"
          @click="refreshData(loadPlaylists)"
        >
          刷新
        </v-btn>
      </div>
    </header>
    <v-card class="playlists-panel">
      <v-progress-linear v-if="playlistLoading" indeterminate color="primary" />
      <div v-if="!playlists.length" class="playlists-empty">
        <v-icon icon="mdi-playlist-music" size="36" />
        <span>{{ playlistLoading ? '正在加载歌单' : '暂无歌单' }}</span>
      </div>
      <v-table v-else class="playlist-table fixed-table">
        <thead>
          <tr>
            <th class="playlist-name-col">歌单</th>
            <th class="playlist-platform-col">平台</th>
            <th class="count-col">歌曲</th>
            <th class="count-col">已存在</th>
            <th class="count-col">等待</th>
            <th class="count-col">已提交</th>
            <th class="count-col">失败</th>
            <th class="status-col">状态</th>
            <th class="time-col">最近同步</th>
            <th class="sticky-action-col playlist-action-col">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="playlist in playlists" :key="playlist.id">
            <td>
              <div class="playlist-title-cell">
                <img
                  v-if="playlist.cover_url"
                  :src="playlist.cover_url"
                  alt=""
                  class="playlist-cover"
                  loading="lazy"
                />
                <div
                  v-else
                  class="playlist-cover playlist-artwork-placeholder"
                  aria-hidden="true"
                >
                  <v-icon icon="mdi-playlist-music" size="26" />
                </div>
                <div class="playlist-title-text">
                  <div class="truncate-text" :title="playlist.name">
                    {{ playlist.name }}
                  </div>
                  <div
                    class="muted truncate-text"
                    :title="playlist.owner_name || '-'"
                  >
                    {{ playlist.owner_name || '-' }}
                  </div>
                </div>
              </div>
            </td>
            <td
              class="truncate-cell"
              :title="playlistPlatformLabel(playlist.platform)"
            >
              {{ playlistPlatformLabel(playlist.platform) }}
            </td>
            <td>{{ playlist.track_count }}</td>
            <td>{{ playlist.existing_count }}</td>
            <td>{{ playlist.waiting_count }}</td>
            <td>{{ playlist.submitted_count }}</td>
            <td>{{ playlist.failed_count }}</td>
            <td>
              <v-btn
                v-if="isPlaylistDownloading(playlist)"
                class="playlist-stop"
                size="small"
                variant="tonal"
                :loading="playlistStoppingIds.includes(playlist.id)"
                :aria-label="`终止下载 ${playlist.name}`"
                title="停止尚未开始的批量下载"
                @click="stopPlaylistDownload(playlist)"
              >
                <span class="playlist-running-label">下载中</span>
                <span class="playlist-stop-label">终止下载</span>
              </v-btn>
              <v-chip
                v-else
                :color="playlistStatusColor(playlist.status)"
                size="small"
                variant="tonal"
              >
                {{ playlistStatusText(playlist.status) }}
              </v-chip>
            </td>
            <td
              class="truncate-cell"
              :title="formatOptionalTime(playlist.last_synced_at)"
            >
              {{ formatOptionalTime(playlist.last_synced_at) }}
            </td>
            <td class="sticky-action-col playlist-action-col">
              <div class="playlist-row-actions">
                <v-btn
                  icon="mdi-eye-outline"
                  color="primary"
                  variant="text"
                  size="small"
                  title="查看"
                  :aria-label="`查看 ${playlist.name}`"
                  @click="viewPlaylist(playlist)"
                />
                <v-btn
                  icon="mdi-sync"
                  color="primary"
                  variant="text"
                  size="small"
                  title="同步来源"
                  :aria-label="`同步来源 ${playlist.name}`"
                  @click="syncPlaylist(playlist)"
                />
                <v-btn
                  icon="mdi-playlist-check"
                  color="primary"
                  variant="text"
                  size="small"
                  title="同步到音乐库"
                  :aria-label="`同步到音乐库 ${playlist.name}`"
                  :loading="
                    playlistLibrarySyncLoadingId === playlist.id || isPlaylistSyncingToLibrary(playlist.id)
                  "
                  :disabled="
                    playlistLibrarySyncLoadingId !== null && playlistLibrarySyncLoadingId !== playlist.id
                  "
                  @click="openPlaylistLibrarySyncDialog(playlist)"
                />
                <v-btn
                  icon="mdi-download"
                  color="primary"
                  variant="text"
                  size="small"
                  title="下载"
                  :aria-label="`下载 ${playlist.name}`"
                  :loading="playlistStartingIds.includes(playlist.id)"
                  :disabled="isPlaylistDownloading(playlist)"
                  @click="downloadPlaylist(playlist)"
                />
                <v-btn
                  icon="mdi-delete-outline"
                  color="error"
                  variant="text"
                  size="small"
                  title="删除"
                  :aria-label="`删除 ${playlist.name}`"
                  @click="openDeletePlaylist(playlist)"
                />
              </div>
            </td>
          </tr>
        </tbody>
      </v-table>
    </v-card>
  </section>
</template>

<style scoped>
.playlists-page {
  gap: 24px;
}
.playlists-heading,
.playlists-heading-title,
.playlists-heading-actions {
  display: flex;
  align-items: center;
  gap: 12px;
}
.playlists-heading {
  justify-content: space-between;
  gap: 20px;
}
.playlists-heading-title {
  flex-wrap: wrap;
}
.playlists-heading h1 {
  margin: 0;
  font-size: 26px;
  font-weight: 700;
  letter-spacing: -0.6px;
  line-height: 1.3;
}
.playlists-heading-title > span {
  color: var(--mp-text-muted);
  font-size: 13px;
}
.playlists-panel {
  min-width: 0;
}
.playlist-table {
  --v-table-row-height: 80px;
}
.playlist-stop {
  min-width: 0;
  padding-inline: 7px;
  color: rgb(var(--v-theme-primary));
}
.playlist-stop-label,
.playlist-stop:is(:hover, :focus-visible) .playlist-running-label {
  display: none;
}
.playlist-stop:is(:hover, :focus-visible) .playlist-stop-label {
  display: inline;
  color: rgb(var(--v-theme-error));
}
@media (hover: none) {
  .playlist-stop .playlist-running-label { display: none; }
  .playlist-stop .playlist-stop-label { display: inline; }
}
.playlist-table :deep(th) {
  color: var(--mp-text-muted);
  font-size: 12px;
}
.playlist-table :deep(td) {
  height: 80px;
  font-size: 13px;
}
.playlist-table :deep(tbody tr:hover td) {
  background: #f8faff;
}
.playlist-table :deep(th.sticky-action-col) {
  background: var(--mp-surface-soft);
}
.playlist-table :deep(.sticky-action-col) {
  padding-inline: 16px;
  box-shadow: -1px 0 0 var(--mp-border);
}
.playlist-title-cell {
  gap: 14px;
}
.playlist-cover {
  width: 48px;
  height: 48px;
  flex: 0 0 48px;
  border-radius: 10px;
}
.playlist-artwork-placeholder {
  display: grid;
  place-items: center;
  background: var(--mp-primary-soft);
  color: rgb(var(--v-theme-primary));
}
.playlist-title-text > :first-child {
  font-weight: 600;
}
.playlist-title-text > .muted {
  margin-top: 4px;
  color: var(--mp-text-muted);
  font-size: 12px;
}
.playlist-row-actions {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 2px;
}
.playlist-action-col {
  width: 240px;
  min-width: 240px;
}
.playlists-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  min-height: 260px;
  padding: 24px;
  color: var(--mp-text-muted);
  font-size: 13px;
}
@media (max-width: 600px) {
  .playlists-page {
    gap: 20px;
  }
  .playlists-heading {
    flex-wrap: wrap;
    gap: 16px;
  }
  .playlists-heading-title {
    flex: 1 1 100%;
  }
  .playlist-action-col {
    width: 120px;
    min-width: 120px;
  }
  .playlist-table :deep(.sticky-action-col) {
    padding-inline: 12px;
  }
  .playlist-row-actions {
    display: grid;
    grid-template-columns: repeat(3, 30px);
    gap: 2px;
  }
  .playlist-row-actions .v-btn {
    width: 30px;
    height: 30px;
  }
}
</style>
