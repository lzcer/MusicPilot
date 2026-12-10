<script setup lang="ts">
import { ref } from 'vue'
import { api } from '../api'
import { useWorkspace } from '../workspace'
import MusicLibraryTracksTable from '../components/MusicLibraryTracksTable.vue'
import type {
  MusicLibraryPlayFrequencyArtist,
  MusicLibraryPlayFrequencyArtistPageResponse,
  MusicLibraryPlayFrequencySong,
  MusicLibraryPlayFrequencySongPageResponse
} from '../types/musicpilot'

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
  openLibraryDeleteDialog,
  syncMusicLibrary,
  notify
} = useWorkspace()

type FrequencyCategory = 'songs' | 'artists'
const frequencyDialog = ref(false)
const frequencyCategory = ref<FrequencyCategory>('songs')
const frequencyPage = ref(1)
const frequencyPageSize = ref(20)
const frequencyTotal = ref(0)
const frequencyLoading = ref(false)
const frequencySongs = ref<MusicLibraryPlayFrequencySong[]>([])
const frequencyArtists = ref<MusicLibraryPlayFrequencyArtist[]>([])

function formatPlayDuration(seconds: number) {
  const totalSeconds = Math.max(seconds || 0, 0)
  const hours = Math.floor(totalSeconds / 3600)
  const minutes = Math.floor((totalSeconds % 3600) / 60)
  if (hours) return `${hours}小时${minutes}分钟`
  return `${minutes}分钟`
}

async function loadFrequencyPage() {
  frequencyLoading.value = true
  try {
    const params = new URLSearchParams({ page: String(frequencyPage.value), page_size: String(frequencyPageSize.value) })
    if (frequencyCategory.value === 'songs') {
      const response = await api<MusicLibraryPlayFrequencySongPageResponse>(`/api/music-library/statistics/frequency/songs?${params.toString()}`)
      frequencySongs.value = response.items
      frequencyArtists.value = []
      frequencyTotal.value = response.total
    } else {
      const response = await api<MusicLibraryPlayFrequencyArtistPageResponse>(`/api/music-library/statistics/frequency/artists?${params.toString()}`)
      frequencyArtists.value = response.items
      frequencySongs.value = []
      frequencyTotal.value = response.total
    }
  } catch (error) {
    notify(error instanceof Error ? error.message : '播放频率加载失败', 'error')
  } finally {
    frequencyLoading.value = false
  }
}

function openFrequencyDialog(category: FrequencyCategory) {
  frequencyCategory.value = category
  frequencyPage.value = 1
  frequencyDialog.value = true
  void loadFrequencyPage()
}

function frequencyPageChanged(page: number) {
  frequencyPage.value = page
  void loadFrequencyPage()
}

function frequencyPageSizeChanged(size: number) {
  frequencyPageSize.value = size
  frequencyPage.value = 1
  void loadFrequencyPage()
}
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
        <dt>歌手</dt>
        <dd>{{ musicLibraryStats?.artists ?? '—' }}</dd>
      </div>
      <div>
        <dt>累计播放</dt>
        <dd>{{ musicLibraryStats?.play_count ?? '—' }}</dd>
      </div>
      <div class="library-duration-stat">
        <dt>播放总时长</dt>
        <dd>{{ musicLibraryStats ? formatPlayDuration(musicLibraryStats.play_duration_seconds) : '—' }}</dd>
      </div>
    </dl>
    <div class="library-frequency">
      <v-card class="library-frequency-panel">
        <div class="library-frequency-heading">
          <h2>播放频率 · 歌曲</h2>
          <v-btn size="small" variant="text" @click="openFrequencyDialog('songs')">更多</v-btn>
        </div>
        <v-list v-if="musicLibraryStats?.play_frequency_songs.length" density="comfortable">
          <v-list-item
            v-for="song in musicLibraryStats.play_frequency_songs"
            :key="song.id"
            :title="song.title"
            :subtitle="[song.artist, song.album].filter(Boolean).join(' · ')"
          >
            <template #append>
              <span class="frequency-count">{{ song.play_count }} 次播放</span>
            </template>
          </v-list-item>
        </v-list>
        <p v-else class="library-frequency-empty">暂无播放记录</p>
      </v-card>
      <v-card class="library-frequency-panel">
        <div class="library-frequency-heading">
          <h2>播放频率 · 歌手</h2>
          <v-btn size="small" variant="text" @click="openFrequencyDialog('artists')">更多</v-btn>
        </div>
        <v-list v-if="musicLibraryStats?.play_frequency_artists.length" density="comfortable">
          <v-list-item
            v-for="artist in musicLibraryStats.play_frequency_artists"
            :key="artist.name"
            :title="artist.name"
          >
            <template #append>
              <span class="frequency-count">{{ artist.play_count }} 次播放</span>
            </template>
          </v-list-item>
        </v-list>
        <p v-else class="library-frequency-empty">暂无播放记录</p>
      </v-card>
    </div>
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
      <MusicLibraryTracksTable
        :tracks="musicLibraryTracks"
        :loading="musicLibraryLoading"
        empty-text="暂无音乐库记录"
        @delete="openLibraryDeleteDialog"
      />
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
    <v-dialog v-model="frequencyDialog" max-width="720" scrollable>
      <v-card class="frequency-dialog-card">
        <v-card-title class="frequency-dialog-title">
          <span>播放频率 · {{ frequencyCategory === 'songs' ? '歌曲' : '歌手' }}</span>
          <v-btn icon="mdi-close" size="small" variant="text" title="关闭" @click="frequencyDialog = false" />
        </v-card-title>
        <v-card-text class="frequency-dialog-content">
          <v-progress-linear v-if="frequencyLoading" indeterminate color="primary" />
          <v-list v-if="frequencyCategory === 'songs'" density="comfortable">
            <v-list-item v-for="(song, index) in frequencySongs" :key="song.id" :title="(frequencyPage - 1) * frequencyPageSize + index + 1 + '. ' + song.title" :subtitle="[song.artist, song.album].filter(Boolean).join(' · ')">
              <template #append><span class="frequency-count">{{ song.play_count }} 次播放</span></template>
            </v-list-item>
          </v-list>
          <v-list v-else density="comfortable">
            <v-list-item v-for="(artist, index) in frequencyArtists" :key="artist.name" :title="(frequencyPage - 1) * frequencyPageSize + index + 1 + '. ' + artist.name">
              <template #append><span class="frequency-count">{{ artist.play_count }} 次播放</span></template>
            </v-list-item>
          </v-list>
          <p v-if="!frequencyLoading && !frequencySongs.length && !frequencyArtists.length" class="library-frequency-empty">暂无播放记录</p>
          <div class="frequency-pagination">
            <v-select :model-value="frequencyPageSize" :items="[20, 50, 100]" density="compact" hide-details label="每页" @update:model-value="frequencyPageSizeChanged" />
            <v-pagination :model-value="frequencyPage" :length="Math.max(1, Math.ceil(frequencyTotal / frequencyPageSize))" density="comfortable" total-visible="5" @update:model-value="frequencyPageChanged" />
            <v-chip variant="outlined">共 {{ frequencyTotal }} 条</v-chip>
          </div>
        </v-card-text>
      </v-card>
    </v-dialog>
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
  grid-template-columns: repeat(5, minmax(0, 1fr));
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
.library-frequency {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
.library-frequency-panel {
  min-width: 0;
}
.library-frequency-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 18px 20px;
  border-bottom: 1px solid var(--mp-border);
}
.library-frequency-heading h2 {
  margin: 0;
  font-size: 16px;
}
.frequency-count {
  color: var(--mp-text-muted);
  font-size: 12px;
}
.library-frequency-empty {
  margin: 0;
  padding: 28px 20px;
  color: var(--mp-text-muted);
  text-align: center;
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
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.library-duration-stat dd {
  font-size: 20px;
}
.frequency-dialog-card {
  max-height: min(86vh, 760px);
}
.frequency-dialog-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid var(--mp-border);
}
.frequency-dialog-content {
  padding: 0 20px 16px;
}
.frequency-pagination {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-top: 12px;
}
.frequency-pagination .v-select {
  width: 100px;
}
@media (max-width: 900px) {
  .library-stats {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .library-stats > div:nth-child(4) {
    border-left: 0;
  }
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
  .library-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .library-stats > div:nth-child(odd) {
    border-left: 0;
  }
  .library-frequency {
    grid-template-columns: 1fr;
  }
  .library-duration-stat dd {
    font-size: 18px;
  }
  .library-search {
    padding: 16px;
    gap: 10px;
  }
  .pagination-row {
    justify-content: center;
    padding: 14px 8px;
    gap: 10px;
  }
  .frequency-pagination {
    flex-wrap: wrap;
    justify-content: center;
  }
}
</style>
