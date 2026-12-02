<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import MusicLibraryTracksTable from '../components/MusicLibraryTracksTable.vue'
import type { Artist, MusicLibraryTrack } from '../types/musicpilot'
import { useWorkspace } from '../workspace'

const props = defineProps<{ artist: Artist | null }>()
const open = defineModel<boolean>({ required: true })
const { fetchMusicLibraryPage, loadArtists, openLibraryDeleteDialog, trimmedInput, notify } =
  useWorkspace()

const minimumLoadingMs = 220
const scrollArea = ref<{ $el: HTMLElement } | null>(null)
const query = ref<string | null>('')
const appliedQuery = ref('')
const tracks = ref<MusicLibraryTrack[]>([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const loading = ref(false)
const errorMessage = ref('')
const pageLength = computed(() => Math.max(1, Math.ceil(total.value / pageSize.value)))
let requestId = 0

async function loadTracks(resetScroll = false) {
  if (!open.value || !props.artist) return
  const id = ++requestId
  loading.value = true
  errorMessage.value = ''
  try {
    const [response] = await Promise.all([
      fetchMusicLibraryPage(page.value, pageSize.value, appliedQuery.value, props.artist.id),
      new Promise<void>((resolve) => window.setTimeout(resolve, minimumLoadingMs))
    ])
    if (id !== requestId) return
    tracks.value = response.items
    total.value = response.total
    if (page.value > pageLength.value) {
      page.value = pageLength.value
      await loadTracks(true)
    } else if (resetScroll && scrollArea.value) {
      scrollArea.value.$el.scrollTop = 0
    }
  } catch (error) {
    if (id !== requestId) return
    errorMessage.value = error instanceof Error ? error.message : '歌曲列表加载失败'
  } finally {
    if (id === requestId) loading.value = false
  }
}

function applyFilters() {
  appliedQuery.value = trimmedInput(query.value)
  query.value = appliedQuery.value
  page.value = 1
  void loadTracks(true)
}

function clearSearch() {
  query.value = ''
  applyFilters()
}

function deleteTrack(track: MusicLibraryTrack) {
  openLibraryDeleteDialog(track, async () => {
    await Promise.all([
      loadTracks(),
      loadArtists().catch((error) =>
        notify(error instanceof Error ? error.message : '歌手库刷新失败', 'error')
      )
    ])
  })
}

watch(open, (visible) => {
  requestId++
  if (!visible) return
  query.value = ''
  appliedQuery.value = ''
  tracks.value = []
  page.value = 1
  total.value = 0
  void loadTracks()
})

onUnmounted(() => {
  requestId++
})
</script>

<template>
  <v-dialog
    v-model="open"
    max-width="1080"
    height="min(760px, calc(100dvh - 48px))"
    scrollable
    aria-labelledby="artist-tracks-title"
  >
    <v-card>
      <v-card-title id="artist-tracks-title" class="artist-tracks-title">
        {{ artist?.name }} · 音乐库歌曲
      </v-card-title>
      <v-card-text ref="scrollArea" class="artist-tracks-body" :aria-busy="loading">
        <v-form class="artist-tracks-search" @submit.prevent="applyFilters">
          <v-text-field
            v-model="query"
            label="搜索该歌手的歌曲"
            prepend-inner-icon="mdi-magnify"
            density="compact"
            hide-details
            clearable
            @click:clear="clearSearch"
          />
          <v-btn type="submit" color="primary" variant="flat">搜索</v-btn>
        </v-form>
        <v-alert v-if="errorMessage" type="error" variant="tonal">{{ errorMessage }}</v-alert>
        <MusicLibraryTracksTable
          v-else
          :tracks="tracks"
          :loading="loading"
          hide-progress
          :empty-text="appliedQuery ? '没有找到符合条件的歌曲' : '该歌手暂无音乐库歌曲'"
          @delete="deleteTrack"
        />
      </v-card-text>
      <v-card-actions class="artist-tracks-footer">
        <v-progress-linear
          :active="loading"
          absolute
          location="top"
          color="primary"
          indeterminate
          aria-label="正在加载歌曲"
        />
        <div v-if="total" class="artist-tracks-pagination">
          <v-select
            v-model="pageSize"
            :items="[10, 20, 50, 100]"
            label="每页"
            density="compact"
            hide-details
            class="page-size-select"
            @update:model-value="applyFilters"
          />
          <v-pagination
            v-model="page"
            :length="pageLength"
            density="comfortable"
            total-visible="5"
            @update:model-value="loadTracks(true)"
          />
          <v-chip variant="outlined" class="mp-info-badge">共 {{ total }} 条</v-chip>
        </div>
        <v-btn variant="text" @click="open = false">关闭</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped>
.artist-tracks-title {
  white-space: normal;
  overflow-wrap: anywhere;
}
.artist-tracks-body {
  min-width: 0;
}
.artist-tracks-search {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}
.artist-tracks-search .v-text-field {
  min-width: 0;
  max-width: 480px;
}
.artist-tracks-footer {
  position: relative;
  flex-wrap: wrap;
  gap: 8px 16px;
  padding: 8px 16px;
  border-top: 1px solid var(--mp-border);
}
.artist-tracks-pagination {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px 12px;
}
.artist-tracks-pagination :deep(.v-pagination__list) {
  flex-wrap: wrap;
}
@media (max-width: 600px) {
  .artist-tracks-body.v-card-text {
    padding-inline: 12px;
  }
  .artist-tracks-pagination {
    flex-basis: 100%;
    justify-content: center;
  }
}
</style>
