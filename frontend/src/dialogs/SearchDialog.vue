<script setup lang="ts">
import { useWorkspace } from '../workspace'

const {
  searchDialog,
  searchText,
  searchArtist,
  searchLoading,
  searchSitesLoading,
  trimmedInput,
  runSearch,
  openDirectSiteSearchConfirm
} = useWorkspace()
</script>

<template>
  <v-dialog v-model="searchDialog" max-width="480" scrollable>
    <v-card class="search-form-card">
      <v-card-title class="search-form-heading">
        <v-icon icon="mdi-magnify" size="22" color="primary" />
        <span>搜索</span>
      </v-card-title>
      <v-card-text class="dialog-stack">
        <p class="search-form-intro">先查找媒体信息，或使用歌曲名直接搜索站点。</p>
        <v-text-field
          v-model="searchText"
          label="歌曲名"
          persistent-hint
          autofocus
          @keyup.enter="runSearch"
        />
        <v-text-field
          v-model="searchArtist"
          label="歌手（可选）"
          hint="直接搜索站点时不会使用"
          persistent-hint
          @keyup.enter="runSearch"
        />
      </v-card-text>
      <v-card-actions class="search-form-actions">
        <v-spacer />
        <v-btn variant="text" @click="searchDialog = false">取消</v-btn>
        <v-btn
          prepend-icon="mdi-server-network"
          variant="text"
          :disabled="!trimmedInput(searchText)"
          :loading="searchSitesLoading"
          @click="openDirectSiteSearchConfirm"
        >
          搜索站点
        </v-btn>
        <v-btn
          color="primary"
          variant="flat"
          prepend-icon="mdi-magnify"
          :disabled="!trimmedInput(searchText) && !trimmedInput(searchArtist)"
          :loading="searchLoading"
          @click="runSearch"
        >
          搜索
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped>
.search-form-heading {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 20px 24px;
  border-bottom: 1px solid var(--mp-border);
  font-size: 18px;
}
.search-form-card .dialog-stack {
  padding: 24px;
  gap: 20px;
}
.search-form-intro {
  margin: 0;
  color: var(--mp-text-muted);
  font-size: 13px;
  line-height: 1.7;
}
.search-form-actions {
  flex-wrap: wrap;
  gap: 8px;
  padding: 16px;
  border-top: 1px solid var(--mp-border);
}
@media (max-width: 400px) {
  .search-form-heading,
  .search-form-card .dialog-stack {
    padding: 20px 16px;
  }
  .search-form-actions {
    padding: 12px;
    gap: 4px;
  }
  .search-form-actions .v-spacer {
    display: none;
  }
  .search-form-actions .v-btn {
    flex: 1 1 auto;
    margin: 0;
  }
}
</style>
