<script setup lang="ts">
import { useWorkspace } from '../workspace'

const {
  refreshData,
  selectedDownloadIds,
  downloadActiveOnly,
  downloadsLoading,
  downloadsLoadFailed,
  filteredDownloads,
  downloadEmptyText,
  allDownloadsSelected,
  someDownloadsSelected,
  downloadCreationTypeText,
  loadDownloads,
  viewDownloadItems,
  retryDownloadProcessing,
  retryingDownloadIds,
  deleteDownloadTask,
  deleteSelectedDownloads,
  progressPercent,
  formatSize,
  downloadStatusText,
  downloadStatusColor
} = useWorkspace()
</script>

<template>
  <section class="downloads-page page-stack">
    <header class="downloads-heading">
      <div>
        <h1>下载管理</h1>
        <p>查看下载任务、刮削状态与文件明细。</p>
      </div>
      <v-btn
        prepend-icon="mdi-refresh"
        color="primary"
        variant="tonal"
        :loading="downloadsLoading"
        @click="refreshData(loadDownloads)"
      >
        刷新
      </v-btn>
    </header>
    <v-card class="downloads-panel">
      <div class="toolbar-row download-toolbar">
        <div class="download-list-heading">
          <h2>任务列表</h2>
          <span v-if="filteredDownloads.length || (!downloadsLoading && !downloadsLoadFailed)">
            {{ filteredDownloads.length }} 个任务
          </span>
        </div>
        <span v-if="selectedDownloadIds.length" class="download-selection-count">
          已选 {{ selectedDownloadIds.length }} 项
        </span>
        <v-btn
          prepend-icon="mdi-delete"
          color="error"
          variant="tonal"
          :disabled="!selectedDownloadIds.length"
          @click="deleteSelectedDownloads"
        >
          删除
        </v-btn>
        <v-switch
          v-model="downloadActiveOnly"
          class="download-active-switch"
          color="primary"
          density="compact"
          hide-details
          inset
          label="仅看活跃"
        />
      </div>
      <div v-if="filteredDownloads.length" class="download-scroll-hint">
        横向滚动可查看完整信息，右侧保留任务操作。
      </div>
      <v-alert
        v-if="downloadsLoadFailed && !downloadsLoading"
        type="error"
        variant="tonal"
        class="ma-4"
      >
        下载任务加载失败，请刷新重试。
      </v-alert>
      <v-progress-linear
        v-if="downloadsLoading && filteredDownloads.length"
        indeterminate
        color="primary"
        aria-label="正在刷新下载任务"
      />
      <div v-if="downloadsLoading && !filteredDownloads.length" class="loading-panel" role="status">
        <v-progress-circular indeterminate color="primary" size="34" width="3" aria-hidden="true" />
        <span>正在加载下载任务</span>
      </div>
      <div v-else-if="!filteredDownloads.length && !downloadsLoadFailed" class="download-empty">
        <v-icon icon="mdi-download" size="30" />
        <span>{{ downloadEmptyText }}</span>
      </div>
      <v-table v-else-if="filteredDownloads.length" class="download-table">
        <thead>
          <tr>
            <th class="select-cell">
              <v-checkbox
                v-model="allDownloadsSelected"
                :indeterminate="someDownloadsSelected"
                aria-label="选择全部下载任务"
                density="compact"
                hide-details
              />
            </th>
            <th class="download-name-cell">名称</th>
            <th class="download-type-cell">下载类型</th>
            <th class="download-size-cell">大小</th>
            <th class="download-status-cell">状态</th>
            <th class="download-progress-cell">下载进度</th>
            <th class="download-path-cell">保存路径</th>
            <th class="download-actions-cell">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in filteredDownloads" :key="row.id || row.torrent_hash || row.name">
            <td class="select-cell">
              <v-checkbox
                v-if="typeof row.id === 'number'"
                v-model="selectedDownloadIds"
                :value="row.id"
                :aria-label="`选择任务 ${row.name}`"
                density="compact"
                hide-details
              />
            </td>
            <td class="download-name-cell">
              <span :title="row.name">{{ row.name }}</span>
              <small v-if="row.source" class="download-source">{{ row.source }}</small>
              <small v-if="row.last_error" class="download-error" :title="row.last_error">
                {{ row.last_error }}
              </small>
            </td>
            <td class="download-type-cell">{{ downloadCreationTypeText(row.creation_type) }}</td>
            <td class="download-size-cell">{{ formatSize(row.size_bytes) }}</td>
            <td class="download-status-cell">
              <v-chip :color="downloadStatusColor(row.state)" size="small" variant="tonal">
                {{ downloadStatusText(row.state) }}
              </v-chip>
            </td>
            <td class="download-progress-cell">
              <div class="download-progress-label">{{ progressPercent(row.progress) }}%</div>
              <v-progress-linear
                :model-value="progressPercent(row.progress)"
                :aria-label="`${row.name} 下载进度`"
                color="primary"
                height="6"
                rounded
              />
            </td>
            <td class="download-path-cell path-cell" :title="row.save_path || '-'">
              {{ row.save_path || '-' }}
            </td>
            <td class="download-actions-cell table-actions" :class="{ 'retry-actions': row.can_retry_processing }">
              <v-btn
                v-if="row.can_retry_processing && typeof row.id === 'number'"
                icon="mdi-refresh"
                color="primary"
                variant="text"
                size="small"
                :title="row.retry_mode === 'library_refresh' ? '重试曲库刷新' : '重试种子 AI 刮削'"
                :aria-label="`${row.retry_mode === 'library_refresh' ? '重试曲库刷新' : '重试种子 AI 刮削'} ${row.name}`"
                :loading="retryingDownloadIds.has(row.id)"
                @click="retryDownloadProcessing(row)"
              />
              <v-btn
                icon="mdi-format-list-bulleted"
                color="primary"
                variant="text"
                size="small"
                title="查看明细"
                :aria-label="`查看明细 ${row.name}`"
                :disabled="typeof row.id !== 'number'"
                @click="viewDownloadItems(row)"
              />
              <v-btn
                icon="mdi-delete"
                color="error"
                variant="text"
                size="small"
                title="删除任务"
                :aria-label="`删除任务 ${row.name}`"
                :disabled="typeof row.id !== 'number'"
                @click="deleteDownloadTask(row)"
              />
            </td>
          </tr>
        </tbody>
      </v-table>
    </v-card>
  </section>
</template>

<style scoped>
.downloads-page {
  gap: 24px;
}
.downloads-heading,
.download-list-heading {
  display: flex;
  align-items: center;
  gap: 12px;
}
.downloads-heading {
  justify-content: space-between;
  gap: 20px;
}
.downloads-heading h1 {
  margin: 0;
  font-size: 26px;
  font-weight: 700;
  line-height: 1.3;
  letter-spacing: -0.6px;
}
.downloads-heading p {
  margin: 8px 0 0;
  color: var(--mp-text-muted);
  font-size: 13px;
  line-height: 1.6;
}
.downloads-heading > .v-btn {
  flex-shrink: 0;
}
.downloads-panel {
  min-width: 0;
}
.download-toolbar {
  padding: 16px 20px;
  border-bottom: 1px solid var(--mp-border);
}
.download-list-heading {
  flex-wrap: wrap;
  margin-right: auto;
}
.download-list-heading h2 {
  font-size: 16px;
  font-weight: 600;
}
.download-list-heading > span,
.download-selection-count {
  color: var(--mp-text-muted);
  font-size: 12px;
}
.download-selection-count {
  color: rgb(var(--v-theme-primary));
}
.download-active-switch {
  margin-left: 4px;
}
.download-scroll-hint {
  display: none;
  padding: 10px 16px;
  color: var(--mp-text-muted);
  background: var(--mp-surface-soft);
  font-size: 12px;
  line-height: 1.6;
}
.download-table :deep(table) {
  min-width: 1120px;
}
.download-table :deep(th) {
  font-size: 12px;
  height: 44px;
}
.download-table :deep(td) {
  height: 76px;
  padding-block: 12px;
  font-size: 13px;
}
.download-table :deep(tbody tr:hover td) {
  background: #f8faff;
}
.download-table .download-name-cell {
  width: 280px;
}
.download-name-cell > span {
  font-weight: 600;
}
.download-source,
.download-error {
  display: block;
  margin-top: 5px;
  overflow: hidden;
  color: var(--mp-text-muted);
  font-size: 12px;
  text-overflow: ellipsis;
}
.download-error {
  color: rgb(var(--v-theme-error));
}
.download-table .download-type-cell {
  width: 100px;
  color: var(--mp-text-muted);
}
.download-table .download-status-cell {
  width: 160px;
}
.download-progress-label {
  margin-bottom: 7px;
  color: var(--mp-text-muted);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.download-path-cell {
  color: var(--mp-text-muted);
}
.download-table .download-actions-cell {
  position: sticky;
  right: 0;
  z-index: 1;
  background: rgb(var(--v-theme-surface));
  box-shadow: -1px 0 0 var(--mp-border);
  text-align: center;
  padding-inline: 8px;
}
.download-table th.download-actions-cell {
  background: var(--mp-surface-soft);
}
.download-table .retry-actions {
  min-width: 132px;
}
.download-empty {
  display: flex;
  min-height: 180px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  padding: 24px;
  color: var(--mp-text-muted);
  font-size: 13px;
}
@media (max-width: 1400px) {
  .download-scroll-hint {
    display: block;
  }
}
@media (max-width: 600px) {
  .downloads-page {
    gap: 20px;
  }
  .downloads-heading {
    align-items: flex-start;
  }
  .download-toolbar {
    padding: 12px;
    gap: 8px;
  }
  .download-list-heading {
    flex-basis: 100%;
  }
  .download-active-switch {
    margin-left: auto;
  }
  .download-table .download-actions-cell {
    width: 96px;
  }
}
</style>
