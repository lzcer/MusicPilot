<script setup lang="ts">
import { useWorkspace } from '../workspace'
import type { MusicLibraryTrack } from '../types/musicpilot'

defineProps<{
  tracks: MusicLibraryTrack[]
  loading: boolean
  hideProgress?: boolean
  emptyText: string
}>()

const emit = defineEmits<{ delete: [track: MusicLibraryTrack] }>()
const { formatDuration, formatSize, openLibraryPlaylistDialog } = useWorkspace()
</script>

<template>
  <v-progress-linear v-if="loading && !hideProgress" indeterminate color="primary" />
  <div v-if="!tracks.length" class="library-empty">
    <v-icon icon="mdi-music-note" size="32" />
    <span>{{ loading ? '正在加载音乐库' : emptyText }}</span>
  </div>
  <v-table v-else class="music-library-table fixed-table">
    <thead>
      <tr>
        <th class="library-title-col">标题</th>
        <th class="library-artist-col">艺人</th>
        <th class="library-album-col">专辑</th>
        <th class="library-track-detail-col">时长</th>
        <th class="library-track-detail-col">大小</th>
        <th class="library-track-detail-col">年份</th>
        <th class="sticky-action-col library-track-action-col">操作</th>
      </tr>
    </thead>
    <tbody>
      <tr v-for="track in tracks" :key="track.id">
        <td class="truncate-cell" :title="track.title">
          {{ track.title || '-' }}
        </td>
        <td class="truncate-cell" :title="track.artist ?? undefined">
          {{ track.artist || '-' }}
        </td>
        <td class="truncate-cell" :title="track.album ?? undefined">
          {{ track.album || '-' }}
        </td>
        <td>{{ formatDuration(track.duration) }}</td>
        <td>{{ formatSize(track.size) }}</td>
        <td>{{ track.year || '-' }}</td>
        <td class="sticky-action-col library-track-action-col">
          <div class="d-flex justify-center ga-1">
            <v-btn
              icon="mdi-playlist-plus"
              color="primary"
              variant="text"
              size="small"
              title="加入歌单"
              aria-label="加入歌单"
              @click="openLibraryPlaylistDialog(track)"
            />
            <v-btn
              icon="mdi-delete-outline"
              variant="text"
              size="small"
              color="error"
              title="删除歌曲"
              aria-label="删除歌曲"
              @click="emit('delete', track)"
            />
          </div>
        </td>
      </tr>
    </tbody>
  </v-table>
</template>

<style scoped>
.music-library-table {
  --v-table-row-height: 60px;
}
.music-library-table :deep(table) {
  min-width: 948px;
}
.library-title-col {
  width: 240px;
}
.library-artist-col {
  width: 150px;
}
.library-album-col {
  width: 210px;
}
.library-track-detail-col {
  width: 84px;
}
.library-track-action-col {
  width: 96px;
}
.music-library-table :deep(th) {
  color: var(--mp-text-muted);
  font-size: 12px;
}
.music-library-table :deep(td) {
  font-size: 13px;
}
.music-library-table :deep(td:first-child) {
  font-weight: 600;
}
.music-library-table :deep(td:nth-child(3)),
.music-library-table :deep(td:nth-child(4)),
.music-library-table :deep(td:nth-child(5)),
.music-library-table :deep(td:nth-child(6)) {
  color: var(--mp-text-muted);
}
.music-library-table :deep(tbody tr:hover td) {
  background: #f8faff;
}
.music-library-table :deep(th.sticky-action-col) {
  background: var(--mp-surface-soft);
}
.music-library-table :deep(.sticky-action-col) {
  padding-inline: 6px;
  box-shadow: -1px 0 0 var(--mp-border);
}
.library-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  min-height: 220px;
  padding: 24px;
  color: var(--mp-text-muted);
  font-size: 13px;
}
@media (max-width: 600px) {
  .library-title-col {
    width: 256px;
  }
  .library-track-action-col {
    width: 80px;
  }
  .library-track-action-col .v-btn {
    width: 30px;
    height: 32px;
  }
}
</style>
