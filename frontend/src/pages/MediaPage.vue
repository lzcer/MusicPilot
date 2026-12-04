<script setup lang="ts">
import { useWorkspace } from '../workspace'

const {
  refreshData,
  mediaFiles,
  mediaLoading,
  mediaLoadFailed,
  mediaQuery,
  mediaPage,
  mediaPageSize,
  mediaTotal,
  selectedMediaIds,
  mediaStatusFilter,
  mediaTypeFilter,
  mediaRetrying,
  mediaManualSubmitting,
  mediaTableHeaders,
  mediaClearDialog,
  mediaClearing,
  mediaPageLength,
  allMediaSelected,
  someMediaSelected,
  mediaStatusFilterOptions,
  loadMedia,
  applyMediaFilters,
  deleteMediaFile,
  deleteSelectedMediaFiles,
  retrySingleMedia,
  openManualOrganize,
  retrySelectedMedia,
  formatTime,
  mediaStatusColor,
  mediaStatusText,
  mediaOperationTypeText,
  mediaOperationReason,
  mediaRemark,
  mediaTableRow,
  mediaDisplayPath
} = useWorkspace()
const mediaTypeOptions = ['', 'copy', 'mapped', 'source'].map((value) => ({
  title: value ? mediaOperationTypeText(value) : '全部',
  value
}))
</script>

<template>
  <section class="organize-page page-stack">
    <header class="organize-heading">
      <div>
        <h1>整理记录</h1>
        <p>查看文件整理结果，处理失败记录与手动匹配元数据。</p>
      </div>
      <v-btn
        prepend-icon="mdi-refresh"
        color="primary"
        variant="tonal"
        :loading="mediaLoading"
        @click="refreshData(loadMedia)"
      >
        刷新
      </v-btn>
    </header>
    <div class="organize-filters" aria-label="整理记录筛选">
      <v-text-field
        v-model="mediaQuery"
        label="搜索整理记录"
        prepend-inner-icon="mdi-magnify"
        hide-details
        clearable
        class="table-search"
        @keyup.enter="applyMediaFilters"
        @click:clear="applyMediaFilters"
      />
      <v-btn prepend-icon="mdi-magnify" color="primary" @click="applyMediaFilters"> 搜索 </v-btn>
      <v-select
        v-model="mediaStatusFilter"
        :items="mediaStatusFilterOptions"
        item-title="title"
        item-value="value"
        label="状态筛选"
        hide-details
        density="compact"
        class="status-filter-select"
        clearable
        @update:model-value="applyMediaFilters"
      />
      <v-select
        v-model="mediaTypeFilter"
        :items="mediaTypeOptions"
        label="类型筛选"
        placeholder="全部"
        hide-details
        density="compact"
        class="status-filter-select"
        clearable
        @update:model-value="applyMediaFilters"
      />
    </div>
    <v-card class="organize-panel">
      <div class="toolbar-row organize-toolbar">
        <div class="organize-list-heading">
          <h2>记录列表</h2>
          <span v-if="selectedMediaIds.length">已选 {{ selectedMediaIds.length }} 项</span>
          <span v-else-if="mediaFiles.length || (!mediaLoading && !mediaLoadFailed)">
            本页 {{ mediaFiles.length }} 条
          </span>
        </div>
        <v-btn
          prepend-icon="mdi-refresh"
          color="primary"
          variant="tonal"
          :disabled="!selectedMediaIds.length || mediaRetrying"
          :loading="mediaRetrying"
          @click="retrySelectedMedia"
        >
          重试
        </v-btn>
        <v-btn
          prepend-icon="mdi-delete"
          color="error"
          variant="tonal"
          :disabled="!selectedMediaIds.length"
          @click="deleteSelectedMediaFiles"
        >
          删除
        </v-btn>
        <v-btn
          prepend-icon="mdi-delete-sweep"
          color="error"
          variant="tonal"
          :disabled="mediaClearing"
          :loading="mediaClearing"
          @click="mediaClearDialog = true"
        >
          清空记录
        </v-btn>
      </div>
      <v-alert
        v-if="mediaLoadFailed && !mediaLoading"
        type="error"
        variant="tonal"
        class="ma-4"
      >
        整理记录加载失败，请刷新重试。
      </v-alert>
      <v-progress-linear
        v-if="mediaLoading && mediaFiles.length"
        indeterminate
        color="primary"
        aria-label="正在更新整理记录"
      />
      <div v-if="mediaLoading && !mediaFiles.length" class="loading-panel" role="status">
        <v-progress-circular indeterminate color="primary" size="34" width="3" aria-hidden="true" />
        <span>正在加载整理记录</span>
      </div>
      <div v-else-if="!mediaFiles.length && !mediaLoadFailed" class="organize-empty">
        <v-icon icon="mdi-folder-outline" size="32" />
        <span>暂无整理记录</span>
      </div>
      <v-data-table
        v-else-if="mediaFiles.length"
        :headers="mediaTableHeaders"
        :items="mediaFiles"
        :items-per-page="-1"
        class="media-table"
        density="comfortable"
        hide-default-footer
        item-value="id"
      >
        <template #header.select>
          <v-checkbox
            v-model="allMediaSelected"
            :indeterminate="someMediaSelected"
            aria-label="选择本页全部整理记录"
            density="compact"
            hide-details
          />
        </template>
        <template #item.select="{ item }">
          <v-checkbox
            v-model="selectedMediaIds"
            :value="mediaTableRow(item).id"
            :aria-label="`选择记录 ${mediaTableRow(item).title || mediaTableRow(item).source_path}`"
            density="compact"
            hide-details
          />
        </template>
        <template #item.title="{ item }">
          <v-tooltip location="top" max-width="420">
            <template #activator="{ props }">
              <span v-bind="props" class="media-single-line-text">
                {{ mediaTableRow(item).title || '-' }}
              </span>
            </template>
            <span class="media-tooltip-text">{{ mediaTableRow(item).title || '-' }}</span>
          </v-tooltip>
        </template>
        <template #item.artist="{ item }">
          <v-tooltip location="top" max-width="420">
            <template #activator="{ props }">
              <span v-bind="props" class="media-single-line-text">
                {{ mediaTableRow(item).artist || '-' }}
              </span>
            </template>
            <span class="media-tooltip-text">{{ mediaTableRow(item).artist || '-' }}</span>
          </v-tooltip>
        </template>
        <template #item.album="{ item }">
          <v-tooltip location="top" max-width="420">
            <template #activator="{ props }">
              <span v-bind="props" class="media-single-line-text">
                {{ mediaTableRow(item).album || '-' }}
              </span>
            </template>
            <span class="media-tooltip-text">{{ mediaTableRow(item).album || '-' }}</span>
          </v-tooltip>
        </template>
        <template #item.operation_time="{ item }">
          {{ formatTime(mediaTableRow(item).operation_time) }}
        </template>
        <template #item.operation_type="{ item }">
          <v-tooltip location="top" max-width="420">
            <template #activator="{ props }">
              <v-chip v-bind="props" size="small" variant="outlined" class="mp-info-badge">
                {{ mediaOperationTypeText(mediaTableRow(item).operation_type) }}
              </v-chip>
            </template>
            <span class="media-tooltip-text">
              {{ mediaOperationReason(mediaTableRow(item)) }}
            </span>
          </v-tooltip>
        </template>
        <template #item.status="{ item }">
          <v-chip
            :color="mediaStatusColor(mediaTableRow(item).status)"
            size="small"
            variant="tonal"
          >
            {{ mediaStatusText(mediaTableRow(item).status) }}
          </v-chip>
        </template>
        <template #item.path="{ item }">
          <div class="media-cell-clip media-path-clip">
            <v-tooltip location="top" max-width="640">
              <template #activator="{ props }">
                <span v-bind="props" class="media-path-text">
                  {{ mediaDisplayPath(mediaTableRow(item)) }}
                </span>
              </template>
              <span class="media-tooltip-text">{{ mediaDisplayPath(mediaTableRow(item)) }}</span>
            </v-tooltip>
          </div>
        </template>
        <template #item.remark="{ item }">
          <div class="media-cell-clip media-remark-clip">
            <v-tooltip location="top" max-width="420">
              <template #activator="{ props }">
                <span v-bind="props" class="media-remark-text">
                  {{ mediaRemark(mediaTableRow(item)) }}
                </span>
              </template>
              <span class="media-tooltip-text">{{ mediaRemark(mediaTableRow(item)) }}</span>
            </v-tooltip>
          </div>
        </template>
        <template #item.actions="{ item }">
          <div class="media-actions">
            <v-btn
              icon="mdi-pencil-box-outline"
              color="primary"
              variant="text"
              size="small"
              title="手动整理"
              :aria-label="`手动整理 ${mediaTableRow(item).title || mediaTableRow(item).source_path}`"
              :disabled="mediaManualSubmitting"
              @click="openManualOrganize(mediaTableRow(item))"
            />
            <v-btn
              icon="mdi-refresh"
              color="primary"
              variant="text"
              size="small"
              title="重试"
              :aria-label="`重试 ${mediaTableRow(item).title || mediaTableRow(item).source_path}`"
              :disabled="mediaRetrying"
              @click="retrySingleMedia(mediaTableRow(item))"
            />
            <v-btn
              icon="mdi-delete"
              color="error"
              variant="text"
              size="small"
              title="删除整理记录"
              :aria-label="`删除整理记录 ${mediaTableRow(item).title || mediaTableRow(item).source_path}`"
              @click="deleteMediaFile(mediaTableRow(item))"
            />
          </div>
        </template>
        <template #no-data>
          <div class="empty-cell">暂无整理记录</div>
        </template>
        <template #bottom></template>
      </v-data-table>
      <div v-if="mediaFiles.length || (!mediaLoading && !mediaLoadFailed)" class="pagination-row">
        <v-select
          v-model="mediaPageSize"
          :items="[20, 50, 100]"
          label="每页"
          density="compact"
          hide-details
          class="page-size-select"
          @update:model-value="applyMediaFilters"
        />
        <v-pagination
          v-model="mediaPage"
          :length="mediaPageLength"
          density="comfortable"
          total-visible="7"
          @update:model-value="loadMedia().catch(() => undefined)"
        />
        <v-chip variant="outlined" class="mp-info-badge">共 {{ mediaTotal }} 条</v-chip>
      </div>
    </v-card>
  </section>
</template>

<style scoped>
.organize-page {
  gap: 24px;
}
.organize-heading,
.organize-list-heading {
  display: flex;
  align-items: center;
  gap: 12px;
}
.organize-heading {
  justify-content: space-between;
  gap: 20px;
}
.organize-heading h1 {
  margin: 0;
  font-size: 26px;
  font-weight: 700;
  letter-spacing: -0.6px;
  line-height: 1.3;
}
.organize-heading p {
  margin: 8px 0 0;
  color: var(--mp-text-muted);
  font-size: 13px;
  line-height: 1.6;
}
.organize-heading > .v-btn {
  flex-shrink: 0;
}
.organize-filters {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  padding: 20px;
  border: 1px solid var(--mp-border);
  border-radius: var(--mp-radius-panel);
  background: rgb(var(--v-theme-surface));
}
.organize-filters .table-search {
  flex: 1 1 260px;
  min-width: 0;
  max-width: none;
}
.organize-filters .status-filter-select {
  flex: 0 1 200px;
  min-width: 160px;
  margin-left: 12px;
}
.organize-panel {
  min-width: 0;
}
.organize-toolbar {
  padding: 16px 20px;
  border-bottom: 1px solid var(--mp-border);
}
.organize-list-heading {
  flex-wrap: wrap;
  margin-right: auto;
}
.organize-list-heading h2 {
  font-size: 16px;
  font-weight: 600;
}
.organize-list-heading > span {
  color: var(--mp-text-muted);
  font-size: 12px;
}
.media-table :deep(th) {
  color: var(--mp-text-muted);
  font-size: 12px;
}
.media-table :deep(td) {
  font-size: 13px;
}
.media-table :deep(tbody tr:hover td) {
  background: #f8faff;
}
.media-table :deep(.v-data-table__td--fixed) {
  background: rgb(var(--v-theme-surface));
  box-shadow: -1px 0 0 var(--mp-border);
}
.media-table :deep(thead .v-data-table__td--fixed) {
  background: var(--mp-surface-soft);
}
.media-table :deep(td:nth-child(2)) {
  font-weight: 600;
}
.media-path-text,
.media-remark-text {
  color: var(--mp-text-muted);
}
.media-actions {
  justify-content: center;
  gap: 2px;
}
.organize-empty {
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
  .organize-page {
    gap: 20px;
  }
  .organize-heading {
    align-items: flex-start;
  }
  .organize-filters {
    padding: 16px;
  }
  .organize-filters .table-search {
    flex-basis: calc(100% - 100px);
  }
  .organize-filters .status-filter-select {
    flex: 1 1 100%;
    margin-left: 0;
  }
  .organize-toolbar {
    padding: 12px;
    gap: 8px;
  }
  .organize-list-heading {
    flex-basis: 100%;
  }
  .media-table :deep(th:last-child),
  .media-table :deep(td:last-child) {
    width: 112px !important;
    min-width: 112px !important;
    padding-inline: 4px;
  }
  .media-actions .v-btn {
    width: 30px;
    height: 30px;
  }
  .pagination-row {
    justify-content: center;
    padding: 14px 8px;
    gap: 10px;
  }
}
</style>
