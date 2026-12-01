<script setup lang="ts">
import { useWorkspace } from '../workspace'

const {
  fileOrganizeDialog,
  fileOrganizing,
  pendingFileOrganizeLabel,
  pendingFileOrganizeHasDirectory,
  confirmFileOrganize
} = useWorkspace()
</script>

<template>
  <v-dialog v-model="fileOrganizeDialog" max-width="480" scrollable>
    <v-card class="file-confirm-card" title="确认整理">
      <v-card-text>
        确定整理{{ pendingFileOrganizeLabel || '选中的项目' }}吗？
        <span v-if="pendingFileOrganizeHasDirectory"
          >目录中的音频文件会批量刮削转移。</span
        >
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn
          variant="text"
          :disabled="fileOrganizing"
          @click="fileOrganizeDialog = false"
        >
          取消
        </v-btn>
        <v-btn
          color="primary"
          variant="flat"
          :loading="fileOrganizing"
          @click="confirmFileOrganize"
        >
          整理
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped>
.file-confirm-card :deep(.v-card-title) {
  padding: 24px 24px 12px;
  font-size: 20px;
  font-weight: 700;
}
.file-confirm-card > .v-card-text {
  padding: 8px 24px 24px;
  font-size: 14px;
  line-height: 1.8;
  overflow-wrap: anywhere;
}
.file-confirm-card > .v-card-actions {
  padding: 12px 24px;
  border-top: 1px solid var(--mp-border);
}
.file-confirm-card .v-card-text > span {
  display: block;
  margin-top: 8px;
  color: var(--mp-text-muted);
}
@media (max-width: 600px) {
  .file-confirm-card :deep(.v-card-title) {
    padding: 20px 16px 12px;
  }
  .file-confirm-card > .v-card-text {
    padding: 8px 16px 20px;
  }
  .file-confirm-card > .v-card-actions {
    padding: 12px 16px;
  }
}
</style>
