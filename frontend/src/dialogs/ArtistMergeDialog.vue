<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api } from '../api'
import TruncatedTableCell from '../components/TruncatedTableCell.vue'
import { useWorkspace } from '../workspace'

type ArtistOption = { id: number; name: string; aliases: string[] }

const { artistMergeDialog, artistMergeForm, confirmMergeArtists } = useWorkspace()
const search = ref('')
const selectedArtist = ref<ArtistOption | null>(null)
const options = ref<ArtistOption[]>([])
const loading = ref(false)
const searchError = ref('')
const merging = ref(false)
// The menu's minimum width is set by the autocomplete field.
const menuProps = { width: 0 }
const items = computed(() => options.value.map((artist) => ({
  ...artist,
  props: { subtitle: artist.aliases.join('、') }
})))

watch(search, (value, _previousValue, onCleanup) => {
  const query = value?.trim() ?? ''
  const controller = new AbortController()
  options.value = []
  searchError.value = ''
  loading.value = true

  const timer = window.setTimeout(async () => {
    try {
      const params = new URLSearchParams({ exclude_id: String(artistMergeForm.value.target_id) })
      if (query) params.set('q', query)
      const result = await api<ArtistOption[]>(`/api/artists/options?${params.toString()}`, {
        signal: controller.signal
      })
      if (!controller.signal.aborted) options.value = result
    } catch (error) {
      if (!controller.signal.aborted) {
        searchError.value = error instanceof Error ? error.message : '搜索歌手失败'
      }
    } finally {
      if (!controller.signal.aborted) loading.value = false
    }
  }, query ? 220 : 0)
  onCleanup(() => {
    window.clearTimeout(timer)
    controller.abort()
  })
}, { immediate: true })

async function mergeSelectedArtist() {
  if (!selectedArtist.value || merging.value) return
  artistMergeForm.value.source_id = selectedArtist.value.id
  merging.value = true
  try {
    await confirmMergeArtists()
  } finally {
    merging.value = false
  }
}
</script>

<template>
  <v-dialog
    v-model="artistMergeDialog"
    :persistent="merging"
    max-width="480"
    scrollable
    class="artist-dialog"
  >
    <v-card class="artist-dialog-card">
      <v-card-title class="artist-dialog-heading">合并歌手</v-card-title>
      <v-card-text class="dialog-stack">
        <p class="mb-2">
          将另一个歌手合并到
          <strong>{{ artistMergeForm.target_name }}</strong> 中。
          被合并歌手的全部别名会转移到目标歌手，被合并歌手删除。
        </p>
        <v-autocomplete
          v-model="selectedArtist"
          v-model:search="search"
          :items="items"
          :menu-props="menuProps"
          :loading="loading"
          :disabled="merging"
          :error-messages="searchError"
          :no-data-text="loading ? '正在搜索歌手' : '没有找到歌手'"
          label="被合并的歌手"
          placeholder="输入歌手名或别名"
          item-title="name"
          item-value="id"
          clearable
          no-filter
          return-object
        >
          <template #item="{ item, props: itemProps }">
            <v-list-item v-bind="itemProps" role="option">
              <template #title>
                <TruncatedTableCell :value="item.title" overflow-only />
              </template>
              <template v-if="item.raw.props.subtitle" #subtitle>
                <TruncatedTableCell :value="item.raw.props.subtitle" overflow-only />
              </template>
            </v-list-item>
          </template>
        </v-autocomplete>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" :disabled="merging" @click="artistMergeDialog = false">取消</v-btn>
        <v-btn
          color="warning"
          variant="flat"
          :disabled="!selectedArtist"
          :loading="merging"
          @click="mergeSelectedArtist"
        >
          合并
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped src="../styles/artist-dialog.css"></style>
