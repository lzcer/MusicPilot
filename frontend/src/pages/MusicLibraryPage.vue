<script setup lang="ts">
import { useWorkspace } from '../workspace'

const {
  musicLibraryQuery,
  musicLibraryPage,
  musicLibraryPageSize,
  musicLibraryTotal,
  musicLibraryStats,
  musicLibraryLoading,
  musicLibraryTracks,
  musicLibraryPageLength,
  loadMusicLibrary,
  applyMusicLibraryFilters,
  openLibraryPlaylistDialog,
  openLibraryDeleteDialog,
  syncMusicLibrary,
  formatSize,
  formatDuration
} = useWorkspace()
</script>

<template>
  <section class="page-stack library-page">
    <header class="library-heading">
      <div class="library-heading-title">
        <h1>音乐库</h1>
        <v-chip size="small" variant="outlined" class="library-source-badge">Navidrome</v-chip>
      </div>
      <v-btn
        prepend-icon="mdi-refresh"
        color="primary"
        variant="tonal"
        :loading="musicLibraryLoading"
        @click="syncMusicLibrary"
      >
        同步
      </v-btn>
    </header>
    <dl class="library-stats">
      <div>
        <dt>歌曲</dt>
        <dd>{{ musicLibraryStats?.songs ?? '—' }}</dd>
      </div>
      <div>
        <dt>专辑</dt>
        <dd>{{ musicLibraryStats?.albums ?? '—' }}</dd>
      </div>
      <div>
        <dt>艺术家</dt>
        <dd>{{ musicLibraryStats?.artists ?? '—' }}</dd>
      </div>
    </dl>
    <v-card class="library-panel">
      <div class="library-search">
        <v-text-field
          v-model="musicLibraryQuery"
          label="搜索音乐库"
          prepend-inner-icon="mdi-magnify"
          hide-details
          clearable
          class="table-search"
          @keydown.enter="applyMusicLibraryFilters"
          @click:clear="applyMusicLibraryFilters"
        />
        <v-btn
          prepend-icon="mdi-magnify"
          color="primary"
          variant="flat"
          @click="applyMusicLibraryFilters"
        >
          查询
        </v-btn>
      </div>
      <v-progress-linear
        v-if="musicLibraryLoading"
        indeterminate
        color="primary"
      />
      <div v-if="!musicLibraryTracks.length" class="library-empty">
        <v-icon icon="mdi-music-note" size="32" />
        <span>{{
          musicLibraryLoading ? '正在加载音乐库' : '暂无音乐库记录'
        }}</span>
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
          <tr v-for="track in musicLibraryTracks" :key="track.id">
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
                  @click="openLibraryDeleteDialog(track)"
                />
              </div>
            </td>
          </tr>
        </tbody>
      </v-table>
      <div class="pagination-row">
        <v-select
          v-model="musicLibraryPageSize"
          :items="[10, 20, 50, 100]"
          density="comfortable"
          hide-details
          label="每页"
          class="page-size-select"
          @update:model-value="applyMusicLibraryFilters"
        />
        <v-pagination
          v-model="musicLibraryPage"
          :length="musicLibraryPageLength"
          density="comfortable"
          total-visible="5"
          @update:model-value="loadMusicLibrary"
        />
        <v-chip v-if="musicLibraryStats" variant="outlined" class="mp-info-badge">
          共 {{ musicLibraryTotal }} 条
        </v-chip>
      </div>
    </v-card>
  </section>
</template>

<style scoped>
.library-source-badge {
  color: var(--mp-text-muted);
  background: var(--mp-surface-soft);
  border-color: var(--mp-border);
}
.library-page {
  gap: 24px;
}
.library-heading,
.library-heading-title {
  display: flex;
  align-items: center;
  gap: 12px;
}
.library-heading {
  justify-content: space-between;
  gap: 20px;
}
.library-heading h1 {
  margin: 0;
  font-size: 26px;
  font-weight: 700;
  line-height: 1.3;
  letter-spacing: -0.6px;
}
.library-heading > .v-btn {
  flex-shrink: 0;
}
.library-stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin: 0;
  padding: 22px 0;
  background: rgb(var(--v-theme-surface));
  border: 1px solid var(--mp-border);
  border-radius: var(--mp-radius-panel);
}
.library-stats > div {
  min-width: 0;
  padding: 0 24px;
}
.library-stats > div + div {
  border-left: 1px solid var(--mp-border);
}
.library-stats dt {
  color: var(--mp-text-muted);
  font-size: 12px;
}
.library-stats dd {
  margin: 8px 0 0;
  font-size: 28px;
  font-weight: 600;
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.library-panel {
  min-width: 0;
}
.library-search {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 20px;
  border-bottom: 1px solid var(--mp-border);
}
.library-search .table-search {
  flex: 1;
  min-width: 0;
  max-width: 480px;
}
.library-search > .v-btn {
  flex-shrink: 0;
}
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
.pagination-row {
  flex-wrap: wrap;
  padding: 16px 20px;
  border-color: var(--mp-border);
}
.pagination-row :deep(.v-pagination__list) {
  flex-wrap: wrap;
}
@media (max-width: 600px) {
  .library-page {
    gap: 20px;
  }
  .library-stats {
    padding: 18px 0;
  }
  .library-stats > div {
    padding: 0 12px;
  }
  .library-stats dd {
    font-size: 22px;
  }
  .library-search {
    padding: 16px;
    gap: 10px;
  }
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
  .pagination-row {
    justify-content: center;
    padding: 14px 8px;
    gap: 10px;
  }
}
</style>
