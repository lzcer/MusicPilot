<script setup lang="ts">
import { useWorkspace } from '../workspace'

const {
  mediaMetadataSearchDialog,
  mediaMetadataSearching,
  manualMetadataSearchQuery,
  manualMetadataSource,
  manualMetadataResults,
  manualOrganizeIsDirectory,
  metadataSourceOptions,
  metadataSourceLabel,
  searchManualMetadata,
  selectManualMetadata
} = useWorkspace()
</script>

<template>
  <v-dialog v-model="mediaMetadataSearchDialog" max-width="920" scrollable>
    <v-card class="metadata-picker-card">
      <v-card-title class="metadata-picker-heading">
        {{ manualOrganizeIsDirectory ? '选择专辑' : '选择元数据' }}
      </v-card-title>
      <v-card-text class="dialog-stack">
        <div class="manual-search-row">
          <v-select
            v-model="manualMetadataSource"
            class="metadata-source-select"
            density="comfortable"
            hide-details
            :items="metadataSourceOptions"
            label="来源"
          />
          <v-text-field
            v-model="manualMetadataSearchQuery"
            class="manual-search-input"
            density="comfortable"
            hide-details
            label="搜索元数据"
            prepend-inner-icon="mdi-magnify"
            @keyup.enter="searchManualMetadata"
          />
          <v-btn
            color="primary"
            prepend-icon="mdi-magnify"
            :loading="mediaMetadataSearching"
            @click="searchManualMetadata"
          >
            搜索
          </v-btn>
        </div>
        <div v-if="mediaMetadataSearching" class="loading-panel">
          <v-progress-circular indeterminate color="primary" size="34" width="3" />
          <span>正在搜索元数据</span>
        </div>
        <div v-else-if="manualMetadataResults.length" class="metadata-result-grid">
          <article
            v-for="item in manualMetadataResults"
            :key="`${item.source || manualMetadataSource}:${item.source_id || item.title}:${item.album || ''}`"
            class="metadata-result-card"
            role="button"
            tabindex="0"
            :aria-label="`${item.title || '-'} · ${item.artist || '未知歌手'}`"
            @click="selectManualMetadata(item)"
            @keydown.enter.prevent="selectManualMetadata(item)"
            @keydown.space.prevent="selectManualMetadata(item)"
          >
            <img v-if="item.cover_url" class="metadata-result-cover" :src="item.cover_url" alt="" />
            <div v-else class="metadata-result-cover metadata-cover-placeholder" aria-hidden="true">
              <v-icon icon="mdi-music-note" size="28" />
            </div>
            <div class="metadata-result-body">
              <div class="metadata-result-title" :title="item.title || '-'">{{ item.title || '-' }}</div>
              <div class="metadata-result-meta">{{ item.artist || '未知歌手' }}</div>
              <div class="metadata-result-meta">{{ item.album || '未知专辑' }}</div>
              <div class="metadata-result-tags">
                <v-chip size="small" variant="outlined" class="mp-info-badge">{{ item.year || '-' }}</v-chip>
                <v-chip size="small" variant="outlined" class="mp-info-badge">
                  {{ metadataSourceLabel(item.source || manualMetadataSource) }}
                </v-chip>
              </div>
              <p v-if="item.lyrics" class="metadata-result-lyrics">{{ item.lyrics }}</p>
            </div>
          </article>
        </div>
        <div v-else class="empty-cell">暂无元数据结果</div>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" @click="mediaMetadataSearchDialog = false">关闭</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped>
.metadata-picker-heading {
  padding: 20px 24px;
  border-bottom: 1px solid var(--mp-border);
  font-size: 18px;
}
.metadata-picker-card .dialog-stack {
  gap: 20px;
}
.metadata-result-grid {
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 280px), 1fr));
  gap: 14px;
}
.metadata-result-card {
  min-width: 0;
  padding: 16px;
  border-color: var(--mp-border);
  border-radius: 12px;
}
.metadata-result-card:focus-visible {
  outline: 2px solid rgb(var(--v-theme-primary));
  outline-offset: 2px;
}
.metadata-result-cover {
  border-radius: 10px;
}
.metadata-cover-placeholder {
  display: grid;
  place-items: center;
  height: 72px;
  background: var(--mp-primary-soft);
  color: rgb(var(--v-theme-primary));
}
.metadata-result-title {
  font-weight: 600;
}
.metadata-picker-card .v-card-actions {
  border-top: 1px solid var(--mp-border);
  padding: 12px 20px;
}
@media (max-width: 600px) {
  .metadata-picker-heading {
    padding: 18px 16px;
  }
  .metadata-picker-card.v-card > .v-card-text {
    padding: 16px;
  }
  .manual-search-input,
  .metadata-source-select {
    flex: 1 1 100%;
    min-width: 0;
  }
  .metadata-result-card {
    padding: 12px;
    gap: 10px;
  }
  .metadata-result-cover {
    flex-basis: 56px;
    width: 56px;
    height: 56px;
  }
}
</style>
