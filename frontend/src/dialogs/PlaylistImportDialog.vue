<script setup lang="ts">
import { useWorkspace } from '../workspace'

const {
  availablePlaylists,
  selectedAvailablePlaylistIds,
  playlistImportUrl,
  playlistImportDialog,
  availablePlaylistLoading,
  importPlaylistUrl,
  importSelectedPlaylists,
  playlistPlatformLabel
} = useWorkspace()
</script>

<template>
  <v-dialog
    v-model="playlistImportDialog"
    max-width="760"
    scrollable
    class="playlist-dialog"
  >
    <v-card class="playlist-dialog-card">
      <v-card-title class="playlist-dialog-heading">导入歌单</v-card-title>
      <v-card-text class="dialog-stack">
        <div class="toolbar-row dialog-filter-row">
          <v-text-field
            v-model="playlistImportUrl"
            label="歌单链接"
            hide-details
            class="platform-select"
            @keyup.enter="importPlaylistUrl"
          />
          <v-btn
            prepend-icon="mdi-link-variant-plus"
            color="primary"
            :loading="availablePlaylistLoading"
            :disabled="!playlistImportUrl.trim()"
            @click="importPlaylistUrl"
          >
            解析
          </v-btn>
        </div>
        <div v-if="!availablePlaylists.length" class="playlist-import-empty">
          请输入歌单链接并解析
        </div>
        <v-table v-else class="playlist-import-table">
          <thead>
            <tr>
              <th class="select-cell"></th>
              <th>封面</th>
              <th>歌单</th>
              <th>平台</th>
              <th>歌曲数</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="playlist in availablePlaylists"
              :key="playlist.import_token || playlist.external_id"
            >
              <td class="select-cell">
                <v-checkbox
                  v-model="selectedAvailablePlaylistIds"
                  :value="playlist.import_token || playlist.external_id"
                  :aria-label="`选择歌单 ${playlist.name}`"
                  density="compact"
                  hide-details
                />
              </td>
              <td>
                <v-img
                  v-if="playlist.cover_url"
                  :src="playlist.cover_url"
                  width="48"
                  height="48"
                  cover
                  class="playlist-cover"
                />
                <div v-else class="playlist-cover playlist-cover-placeholder">
                  <v-icon icon="mdi-playlist-music" size="24" />
                </div>
              </td>
              <td>
                <div class="font-weight-medium">{{ playlist.name }}</div>
                <div class="muted-text">{{ playlist.owner_name || '-' }}</div>
              </td>
              <td>
                {{
                  playlist.platform
                    ? playlistPlatformLabel(playlist.platform)
                    : '-'
                }}
              </td>
              <td>{{ playlist.track_count }}</td>
            </tr>
          </tbody>
        </v-table>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn
          variant="text"
          :disabled="availablePlaylistLoading"
          @click="playlistImportDialog = false"
        >
          取消
        </v-btn>
        <v-btn
          color="primary"
          variant="flat"
          :loading="availablePlaylistLoading"
          :disabled="!selectedAvailablePlaylistIds.length"
          @click="importSelectedPlaylists"
        >
          确认同步
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped src="../styles/playlist-dialog.css"></style>
<style scoped>
.playlist-import-empty {
  display: grid;
  place-items: center;
  min-height: 160px;
  padding: 24px;
  color: var(--mp-text-muted);
  font-size: 13px;
}
.playlist-import-table :deep(table) {
  min-width: 560px;
}
.playlist-import-table :deep(td) {
  padding-block: 12px;
}
.playlist-cover {
  border-radius: 10px;
}
.playlist-cover-placeholder {
  background: var(--mp-primary-soft);
  color: rgb(var(--v-theme-primary));
}
</style>
