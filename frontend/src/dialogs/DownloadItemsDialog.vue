<script setup lang="ts">
import { useWorkspace } from '../workspace'
import ScrollableTable from '../components/ScrollableTable.vue'
import TruncatedTableCell from '../components/TruncatedTableCell.vue'

const {
  downloadTaskItems,
  selectedDownloadTask,
  downloadItemsDialog,
  downloadItemsLoading,
  formatSize,
  downloadStatusText,
  downloadStatusColor,
  downloadTaskItemStatusText,
  downloadTaskItemStatusColor
} = useWorkspace()
</script>

<template>
  <v-dialog v-model="downloadItemsDialog" max-width="1120" scrollable>
    <v-card class="download-items-card">
      <v-card-title class="download-items-heading">
        <div class="download-items-title">
          <v-icon icon="mdi-format-list-bulleted" color="primary" size="22" />
          <span>下载明细</span>
        </div>
        <p v-if="selectedDownloadTask?.name">{{ selectedDownloadTask.name }}</p>
      </v-card-title>
      <div class="download-items-summary">
        <v-chip
          v-if="selectedDownloadTask"
          :color="downloadStatusColor(selectedDownloadTask.state)"
          size="small"
          variant="tonal"
        >
          {{ downloadStatusText(selectedDownloadTask.state) }}
        </v-chip>
        <span v-if="!downloadItemsLoading">{{ downloadTaskItems.length }} 个文件</span>
        <span class="download-items-hint">横向滚动查看匹配信息、刮削状态与错误详情。</span>
      </div>
      <v-card-text class="download-items-body">
        <div v-if="downloadItemsLoading" class="download-items-loading" role="status">
          <v-progress-circular indeterminate color="primary" size="30" width="3" />
          <span>正在加载文件明细</span>
        </div>
        <div v-else-if="!downloadTaskItems.length" class="download-items-loading">暂无明细</div>
        <ScrollableTable v-else class="fixed-table download-items-table" :min-width="1360">
          <thead>
            <tr>
              <th class="download-item-file-col">文件名</th>
              <th class="download-item-size-col">大小</th>
              <th class="download-item-title-col">解析标题</th>
              <th class="download-item-artist-col">任务艺术家</th>
              <th class="download-item-title-col">匹配标题</th>
              <th class="download-item-artist-col">匹配艺术家</th>
              <th class="download-item-album-col">专辑</th>
              <th class="download-item-status-col">状态</th>
              <th class="download-item-error-col">错误</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in downloadTaskItems" :key="item.id">
              <td><TruncatedTableCell :value="item.file_name" :tooltip="item.file_path" /></td>
              <td>{{ formatSize(item.size_bytes) }}</td>
              <td><TruncatedTableCell :value="item.parsed_title || '-'" /></td>
              <td><TruncatedTableCell :value="item.artist || '-'" /></td>
              <td><TruncatedTableCell :value="item.metadata_title || '-'" /></td>
              <td><TruncatedTableCell :value="item.metadata_artist || '-'" /></td>
              <td><TruncatedTableCell :value="item.metadata_album || '-'" /></td>
              <td>
                <v-chip
                  :color="downloadTaskItemStatusColor(item.status)"
                  size="small"
                  variant="tonal"
                >
                  {{ downloadTaskItemStatusText(item.status) }}
                </v-chip>
              </td>
              <td><TruncatedTableCell :value="item.last_error || '-'" /></td>
            </tr>
          </tbody>
        </ScrollableTable>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" @click="downloadItemsDialog = false">关闭</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped>
.download-items-heading {
  flex: 0 0 auto;
  padding: 20px 24px;
  border-bottom: 1px solid var(--mp-border);
  white-space: normal;
}
.download-items-title {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 18px;
}
.download-items-heading p {
  max-height: 72px;
  overflow-y: auto;
  margin: 10px 0 0;
  color: var(--mp-text-muted);
  font-size: 13px;
  font-weight: 400;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.download-items-summary {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 16px;
  padding: 16px 24px;
  color: var(--mp-text-muted);
  font-size: 12px;
}
.download-items-hint {
  margin-left: auto;
}
.download-items-card .download-items-body {
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
  padding: 0 24px 20px;
}
.download-items-table {
  display: flex;
  flex: 1 1 auto;
  min-height: 0;
  border: 1px solid var(--mp-border);
  border-radius: 12px;
}
.download-items-table :deep(.v-table) {
  width: 100%;
  min-height: 0;
}
.download-items-table :deep(.v-table__wrapper) {
  overflow: auto;
}
.download-items-table :deep(th) {
  position: sticky;
  top: 0;
  z-index: 1;
  background: var(--mp-surface-soft);
  height: 44px;
  font-size: 12px;
}
.download-items-table :deep(td) {
  height: 58px;
  font-size: 13px;
}
.download-items-table :deep(tbody tr:hover) {
  background: var(--mp-surface-soft);
}
.download-items-table :deep(td:first-child) {
  font-weight: 500;
}
.download-items-loading {
  display: flex;
  min-height: 220px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  color: var(--mp-text-muted);
  font-size: 13px;
}
.download-items-card .v-card-actions {
  padding: 12px 20px;
  border-top: 1px solid var(--mp-border);
}
@media (max-width: 600px) {
  .download-items-heading,
  .download-items-summary {
    padding: 16px;
  }
  .download-items-hint {
    flex-basis: 100%;
    margin-left: 0;
    line-height: 1.6;
  }
  .download-items-card .download-items-body {
    padding: 0 12px 16px;
  }
}
</style>
