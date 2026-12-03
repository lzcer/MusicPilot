<script setup lang="ts">
import { ref } from 'vue'
import ArtistTracksDialog from '../dialogs/ArtistTracksDialog.vue'
import type { Artist } from '../types/musicpilot'
import { useWorkspace } from '../workspace'

const {
  refreshData,
  artists,
  artistQuery,
  artistPage,
  artistPageSize,
  artistTotal,
  artistLoading,
  artistBuilding,
  artistPageLength,
  loadArtists,
  applyArtistFilters,
  buildArtistLibrary,
  clearAndRebuildArtistLibrary,
  openArtistEditDialog,
  openArtistAliasDialog,
  openArtistMergeDialog
} = useWorkspace()

const artistTracksOpen = ref(false)
const selectedArtist = ref<Artist | null>(null)
let artistTracksTrigger: HTMLElement | null = null

function showArtistTracks(artist: Artist, event: MouseEvent) {
  artistTracksTrigger = event.currentTarget as HTMLElement
  selectedArtist.value = artist
  artistTracksOpen.value = true
}

function restoreArtistTracksFocus() {
  artistTracksTrigger?.focus({ preventScroll: true })
}
</script>

<template>
  <section class="page-stack artists-page">
    <header class="artists-heading">
      <div class="artists-heading-title">
        <h1>歌手库</h1>
        <span v-if="artistTotal">共 {{ artistTotal }} 个歌手</span>
      </div>
      <v-btn
        prepend-icon="mdi-refresh"
        color="primary"
        variant="tonal"
        :loading="artistLoading"
        @click="refreshData(loadArtists)"
      >
        刷新
      </v-btn>
    </header>
    <v-card class="artists-panel">
      <div class="artists-toolbar">
        <div class="artists-search">
          <v-text-field
            v-model="artistQuery"
            label="搜索歌手或别名"
            prepend-inner-icon="mdi-magnify"
            hide-details
            clearable
            class="table-search"
            @keyup.enter="applyArtistFilters"
            @click:clear="applyArtistFilters"
          />
          <v-btn
            prepend-icon="mdi-magnify"
            color="primary"
            variant="flat"
            @click="applyArtistFilters"
            >搜索</v-btn
          >
        </div>
        <div class="artists-build-actions">
          <v-btn
            color="primary"
            variant="tonal"
            prepend-icon="mdi-database-plus"
            :loading="artistBuilding"
            @click="buildArtistLibrary"
          >
            从曲库构建
          </v-btn>
          <v-btn
            color="warning"
            variant="tonal"
            prepend-icon="mdi-database-refresh"
            :loading="artistBuilding"
            @click="clearAndRebuildArtistLibrary"
          >
            清空并重建
          </v-btn>
        </div>
      </div>
      <v-progress-linear v-if="artistLoading" indeterminate color="primary" />
      <div v-if="!artists.length" class="artists-empty">
        <v-icon icon="mdi-account-music-outline" size="32" />
        <span>{{
          artistLoading
            ? '正在加载歌手库'
            : '暂无歌手数据，点击「从曲库构建」按钮自动生成'
        }}</span>
      </div>
      <v-table v-else class="artists-table fixed-table">
        <thead>
          <tr>
            <th class="artist-name-col">歌手名（权威名）</th>
            <th class="artist-song-count-col" aria-sort="descending">歌曲数</th>
            <th class="artist-normalized-col">归一化名</th>
            <th>别名</th>
            <th class="sticky-action-col artist-actions-col">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="artist in artists" :key="artist.id">
            <td>
              <strong>{{ artist.name }}</strong>
            </td>
            <td>
              <v-btn
                variant="text"
                color="primary"
                size="small"
                class="artist-song-count"
                aria-haspopup="dialog"
                :aria-label="`查看 ${artist.name} 的 ${artist.song_count} 首歌曲`"
                @click="showArtistTracks(artist, $event)"
              >
                {{ artist.song_count }}
              </v-btn>
            </td>
            <td class="muted">{{ artist.normalized_name }}</td>
            <td>
              <div v-if="artist.aliases.length" class="alias-list">
                <v-chip
                  v-for="alias in artist.aliases"
                  :key="alias.alias"
                  size="x-small"
                  variant="outlined"
                  class="alias-chip mp-info-badge"
                  :title="alias.alias"
                >
                  {{ alias.alias }}
                </v-chip>
              </div>
              <span v-else class="muted">-</span>
            </td>
            <td class="sticky-action-col artist-actions-col">
              <div class="artist-row-actions">
                <v-btn
                  icon="mdi-pencil-outline"
                  color="primary"
                  variant="text"
                  size="small"
                  title="编辑"
                  :aria-label="`编辑 ${artist.name}`"
                  @click="openArtistEditDialog(artist)"
                />
                <v-btn
                  icon="mdi-book-plus"
                  color="primary"
                  variant="text"
                  size="small"
                  title="添加别名"
                  :aria-label="`添加别名 ${artist.name}`"
                  @click="openArtistAliasDialog(artist)"
                />
                <v-btn
                  icon="mdi-call-merge"
                  color="warning"
                  variant="text"
                  size="small"
                  title="合并到此歌手"
                  :aria-label="`合并到此歌手 ${artist.name}`"
                  @click="openArtistMergeDialog(artist)"
                />
              </div>
            </td>
          </tr>
        </tbody>
      </v-table>
      <div class="pagination-row">
        <v-select
          v-model="artistPageSize"
          :items="[20, 50, 100]"
          label="每页"
          density="compact"
          hide-details
          class="page-size-select"
          @update:model-value="applyArtistFilters"
        />
        <v-pagination
          v-model="artistPage"
          :length="artistPageLength"
          density="comfortable"
          total-visible="7"
          @update:model-value="loadArtists"
        />
      </div>
    </v-card>
    <ArtistTracksDialog
      v-model="artistTracksOpen"
      :artist="selectedArtist"
      @after-leave="restoreArtistTracksFocus"
    />
  </section>
</template>

<style scoped>
.artists-page {
  gap: 24px;
}
.artists-heading,
.artists-heading-title,
.artists-search,
.artists-build-actions {
  display: flex;
  align-items: center;
  gap: 12px;
}
.artists-heading {
  justify-content: space-between;
  gap: 20px;
}
.artists-heading-title {
  flex-wrap: wrap;
}
.artists-heading h1 {
  margin: 0;
  font-size: 26px;
  font-weight: 700;
  letter-spacing: -0.6px;
  line-height: 1.3;
}
.artists-heading-title > span {
  color: var(--mp-text-muted);
  font-size: 13px;
}
.artists-heading > .v-btn {
  flex-shrink: 0;
}
.artists-panel {
  min-width: 0;
}
.artists-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 16px 24px;
  padding: 20px;
  border-bottom: 1px solid var(--mp-border);
}
.artists-search {
  flex: 1 1 320px;
  min-width: 0;
}
.artists-search .table-search {
  flex: 1;
  min-width: 0;
  max-width: none;
}
.artists-build-actions {
  flex-wrap: wrap;
  gap: 8px;
}
.artists-search > .v-btn {
  flex-shrink: 0;
}
.artists-table {
  --v-table-row-height: 64px;
}
.artists-table :deep(table) {
  min-width: 860px;
}
.artist-name-col {
  width: 220px;
}
.artist-song-count-col {
  width: 96px;
}
.artist-song-count {
  min-width: 0;
  padding-inline: 8px;
  margin-inline: -8px;
  font-variant-numeric: tabular-nums;
}
.artist-normalized-col {
  width: 210px;
}
.artist-actions-col {
  width: 136px;
  right: 0;
}
.artists-table :deep(th) {
  color: var(--mp-text-muted);
  font-size: 12px;
}
.artists-table :deep(td) {
  padding-block: 12px;
  font-size: 13px;
  white-space: normal;
  overflow-wrap: anywhere;
}
.artists-table :deep(td:nth-child(3)) {
  color: var(--mp-text-muted);
}
.artists-table :deep(tbody tr:hover td) {
  background: #f8faff;
}
.artists-table :deep(th.sticky-action-col) {
  background: var(--mp-surface-soft);
}
.artists-table :deep(.sticky-action-col) {
  padding-inline: 8px;
  box-shadow: -1px 0 0 var(--mp-border);
}
.artist-row-actions {
  display: flex;
  justify-content: center;
  align-items: center;
  gap: 2px;
}
.alias-list {
  gap: 6px;
  padding-block: 8px;
}
.alias-chip {
  max-width: 100%;
}
.artists-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  min-height: 220px;
  padding: 24px;
  color: var(--mp-text-muted);
  font-size: 13px;
  text-align: center;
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
  .artists-page {
    gap: 20px;
  }
  .artists-toolbar {
    padding: 16px;
  }
  .artists-search {
    flex-basis: 100%;
    gap: 10px;
  }
  .artist-name-col {
    width: 136px;
  }
  .artist-song-count-col {
    width: 80px;
  }
  .artist-actions-col {
    width: 108px;
  }
  .artists-table :deep(.sticky-action-col) {
    padding-inline: 4px;
  }
  .artist-row-actions .v-btn {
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
