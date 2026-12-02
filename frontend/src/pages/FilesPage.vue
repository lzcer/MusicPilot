<script setup lang="ts">
import { useWorkspace } from '../workspace'

const {
  mediaManualSubmitting,
  fileRootType,
  fileEntries,
  selectedFilePaths,
  filePath,
  fileParent,
  fileRoot,
  fileLoading,
  fileError,
  fileSearchQuery,
  fileOrganizing,
  fileRootTypeOptions,
  fileBreadcrumbs,
  allFilesSelected,
  someFilesSelected,
  trimmedInput,
  openFileManualOrganize,
  loadFiles,
  openFileEntry,
  isAudioFile,
  openFileDetail,
  runFileSearch,
  clearFileSearch,
  openFileOrganize,
  organizeSelectedFiles,
  openFileDelete,
  deleteSelectedFiles,
  changeFileRootType,
  formatSize,
  formatTime
} = useWorkspace()
</script>

<template>
  <section class="page-stack files-page">
    <header class="files-heading">
      <h1>文件管理</h1>
      <v-btn
        prepend-icon="mdi-refresh"
        color="primary"
        variant="tonal"
        :loading="fileLoading"
        @click="loadFiles(filePath)"
      >
        刷新
      </v-btn>
    </header>
    <v-card class="files-navigation">
      <div class="files-navigation-controls">
        <div class="files-location">
          <v-select
            :model-value="fileRootType"
            :items="fileRootTypeOptions"
            item-title="title"
            item-value="value"
            label="当前目录"
            hide-details
            class="file-root-select"
            :disabled="fileLoading"
            @update:model-value="changeFileRootType"
          /><v-btn
            prepend-icon="mdi-arrow-up"
            color="primary"
            variant="tonal"
            :disabled="fileParent === null || fileLoading"
            @click="loadFiles(fileParent || '')"
          >
            上级目录
          </v-btn>
        </div>
        <div class="files-search">
          <v-text-field
            v-model="fileSearchQuery"
            label="搜索文件"
            prepend-inner-icon="mdi-magnify"
            hide-details
            clearable
            class="file-search"
            @keyup.enter="runFileSearch"
            @click:clear="clearFileSearch"
          /><v-btn
            prepend-icon="mdi-magnify"
            color="primary"
            variant="flat"
            :loading="fileLoading"
            @click="runFileSearch"
          >
            搜索
          </v-btn>
        </div>
      </div>
      <div v-if="fileRoot" class="files-root-path">
        <v-icon icon="mdi-folder-outline" size="18" color="primary" />
        <span>{{ fileRoot }}</span>
      </div>
    </v-card>
    <v-card class="files-panel">
      <div class="files-list-toolbar">
        <div class="file-breadcrumbs" aria-label="目录路径">
          <button
            v-for="(item, index) in fileBreadcrumbs"
            :key="item.path"
            class="file-breadcrumb"
            type="button"
            :disabled="item.path === filePath || fileLoading"
            @click="loadFiles(item.path)"
          >
            <span v-if="index > 0">/</span>
            {{ item.title }}
          </button>
        </div>
        <div class="files-batch-actions">
          <span v-if="fileEntries.length || !fileLoading" class="files-count">{{
            selectedFilePaths.length
              ? `已选 ${selectedFilePaths.length} 项`
              : `${fileEntries.length} 个项目`
          }}</span>
          <v-btn
            prepend-icon="mdi-playlist-check"
            color="primary"
            variant="tonal"
            :disabled="
              fileRootType !== 'source' ||
              !selectedFilePaths.length ||
              fileLoading ||
              fileOrganizing
            "
            @click="organizeSelectedFiles"
          >
            批量整理 </v-btn
          ><v-btn
            prepend-icon="mdi-delete"
            color="error"
            variant="tonal"
            :disabled="!selectedFilePaths.length || fileLoading"
            @click="deleteSelectedFiles"
          >
            删除
          </v-btn>
        </div>
      </div>
      <v-progress-linear v-if="fileLoading" indeterminate color="primary" />
      <div
        v-if="fileError || (!fileEntries.length && !fileLoading)"
        class="files-empty"
        :role="fileError ? 'alert' : undefined"
      >
        <v-icon
          :icon="fileError ? 'mdi-alert-circle-outline' : 'mdi-folder-outline'"
          :color="fileError ? 'error' : 'primary'"
          size="32"
        />
        <span>{{
          fileError ||
          (trimmedInput(fileSearchQuery) ? '没有匹配文件' : '目录为空')
        }}</span>
      </div>
      <v-table v-else class="files-table fixed-table">
        <thead>
          <tr>
            <th class="select-cell">
              <v-checkbox
                v-model="allFilesSelected"
                aria-label="选择全部项目"
                :indeterminate="someFilesSelected"
                density="compact"
                hide-details
              />
            </th>
            <th class="files-name-col">名称</th>
            <th class="files-type-col">类型</th>
            <th class="files-size-col">大小</th>
            <th class="files-time-col">修改时间</th>
            <th class="sticky-action-col files-actions-col">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="entry in fileEntries"
            :key="entry.path"
            :class="{ 'file-row-clickable': entry.type === 'directory' }"
            @click="openFileEntry(entry)"
          >
            <td class="select-cell" @click.stop>
              <v-checkbox
                v-model="selectedFilePaths"
                :aria-label="`选择 ${entry.name}`"
                :value="entry.path"
                density="compact"
                hide-details
              />
            </td>
            <td>
              <div class="file-name-cell">
                <v-icon
                  :icon="
                    entry.type === 'directory'
                      ? 'mdi-folder-outline'
                      : 'mdi-file-music-outline'
                  "
                  size="22"
                  color="primary"
                />
                <button
                  class="file-name-button"
                  type="button"
                  :disabled="entry.type !== 'directory'"
                  @click.stop="openFileEntry(entry)"
                >
                  {{ entry.name }}
                </button>
              </div>
            </td>
            <td>
              <v-chip size="x-small" variant="outlined" class="mp-info-badge">{{
                entry.type === 'directory' ? '目录' : '文件'
              }}</v-chip>
            </td>
            <td>
              {{ entry.type === 'directory' ? '-' : formatSize(entry.size) }}
            </td>
            <td>
              {{ entry.modified_at ? formatTime(entry.modified_at) : '-' }}
            </td>
            <td class="sticky-action-col files-actions-col">
              <div class="files-row-actions">
                <v-btn
                  v-if="isAudioFile(entry)"
                  icon="mdi-eye-outline"
                  color="primary"
                  variant="text"
                  size="small"
                  title="查看"
                  :aria-label="`查看 ${entry.name}`"
                  @click.stop="openFileDetail(entry)"
                />
                <v-btn
                  icon="mdi-playlist-check"
                  :aria-label="`整理 ${entry.name}`"
                  color="primary"
                  variant="text"
                  size="small"
                  :disabled="fileRootType !== 'source' || fileOrganizing"
                  :title="
                    fileRootType === 'source' ? '整理' : '映射目录不能整理'
                  "
                  @click.stop="openFileOrganize(entry)"
                />
                <v-btn
                  icon="mdi-pencil-box-outline"
                  :aria-label="`手动整理 ${entry.name}`"
                  color="primary"
                  variant="text"
                  size="small"
                  :disabled="fileRootType !== 'source' || mediaManualSubmitting"
                  :title="
                    fileRootType === 'source'
                      ? '手动整理'
                      : '仅源目录可手动整理'
                  "
                  @click.stop="openFileManualOrganize(entry)"
                />
                <v-btn
                  icon="mdi-delete"
                  color="error"
                  variant="text"
                  size="small"
                  title="删除"
                  :aria-label="`删除 ${entry.name}`"
                  @click.stop="openFileDelete(entry)"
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
.files-page {
  gap: 24px;
}
.files-heading,
.files-navigation-controls,
.files-location,
.files-search,
.files-list-toolbar,
.files-batch-actions {
  display: flex;
  align-items: center;
  gap: 12px;
}
.files-heading {
  justify-content: space-between;
}
.files-heading h1 {
  margin: 0;
  font-size: 26px;
  font-weight: 700;
  letter-spacing: -0.6px;
}
.files-navigation {
  padding: 20px;
}
.files-navigation-controls {
  flex-wrap: wrap;
  gap: 16px 24px;
}
.files-location {
  flex: 1 1 280px;
  min-width: 0;
}
.file-root-select {
  flex: 1;
  min-width: 0;
  max-width: 180px;
}
.files-search {
  flex: 1 1 320px;
  min-width: 0;
}
.file-search {
  flex: 1;
  min-width: 0;
  max-width: none;
}
.files-location > .v-btn,
.files-search > .v-btn {
  flex-shrink: 0;
}
.files-root-path {
  display: flex;
  align-items: start;
  gap: 8px;
  margin-top: 16px;
  color: var(--mp-text-muted);
  font-size: 12px;
  overflow-wrap: anywhere;
}
.files-root-path .v-icon {
  flex-shrink: 0;
}
.files-panel {
  min-width: 0;
}
.files-list-toolbar {
  justify-content: space-between;
  flex-wrap: wrap;
  padding: 16px 20px;
  border-bottom: 1px solid var(--mp-border);
}
.file-breadcrumbs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
  margin: 0;
}
.file-breadcrumb {
  color: rgb(var(--v-theme-primary));
  font-size: 13px;
  overflow-wrap: anywhere;
  text-align: left;
}
.file-breadcrumb:disabled {
  color: var(--mp-text-muted);
}
.file-breadcrumb span {
  margin-right: 6px;
  color: var(--mp-text-muted);
}
.files-batch-actions {
  flex-wrap: wrap;
  gap: 8px;
}
.files-count {
  color: var(--mp-text-muted);
  font-size: 12px;
  margin-right: 4px;
}
.files-table {
  --v-table-row-height: 66px;
}
.files-table :deep(table) {
  min-width: 920px;
}
.files-name-col {
  width: auto;
}
.files-type-col {
  width: 76px;
}
.files-size-col {
  width: 100px;
}
.files-time-col {
  width: 164px;
}
.files-actions-col {
  width: 200px;
  right: 0;
}
.files-table :deep(th) {
  color: var(--mp-text-muted);
  font-size: 12px;
}
.files-table :deep(td) {
  font-size: 13px;
  padding-block: 12px;
}
.files-table :deep(td:nth-child(4)),
.files-table :deep(td:nth-child(5)) {
  color: var(--mp-text-muted);
}
.file-name-cell {
  min-width: 0;
  align-items: start;
}
.file-name-cell > .v-icon {
  flex-shrink: 0;
}
.file-name-button {
  white-space: normal;
  overflow-wrap: anywhere;
  line-height: 1.65;
}
.files-table :deep(th.sticky-action-col) {
  background: var(--mp-surface-soft);
}
.files-table :deep(.sticky-action-col) {
  padding-inline: 16px;
  box-shadow: -1px 0 0 var(--mp-border);
}
.files-table :deep(tbody tr:hover td) {
  background: #f8faff;
}
.files-row-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 2px;
}
.files-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  min-height: 240px;
  padding: 24px;
  color: var(--mp-text-muted);
  font-size: 13px;
  text-align: center;
  overflow-wrap: anywhere;
}
@media (max-width: 600px) {
  .files-page {
    gap: 20px;
  }
  .files-navigation,
  .files-list-toolbar {
    padding: 16px;
  }
  .files-location,
  .files-search {
    flex-basis: 100%;
    gap: 8px;
  }
  .file-root-select {
    max-width: none;
  }
  .files-list-toolbar {
    gap: 16px;
  }
  .files-batch-actions {
    width: 100%;
  }
  .files-count {
    width: 100%;
  }
  .files-table :deep(table) {
    min-width: 760px;
  }
  .files-actions-col {
    width: 88px;
  }
  .files-table :deep(.sticky-action-col) {
    padding-inline: 10px;
  }
  .files-row-actions {
    display: grid;
    grid-template-columns: repeat(2, 32px);
    justify-content: center;
    gap: 0;
  }
  .files-row-actions > .v-btn {
    width: 32px;
    height: 32px;
  }
}
</style>
