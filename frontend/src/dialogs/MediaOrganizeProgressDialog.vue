<script setup lang="ts">
import { computed } from 'vue'
import { useWorkspace } from '../workspace'

const {
  mediaRetrying, pendingMediaRetryLabel, manualOrganizeTarget,
  manualOrganizeProgress, backgroundManualOrganize
} = useWorkspace()
const targetLabel = computed(() => mediaRetrying.value
  ? pendingMediaRetryLabel.value
  : manualOrganizeTarget.value?.source_path)
</script>

<template>
  <v-dialog :model-value="true" persistent max-width="760" scrollable>
    <v-card class="mp-dialog-card manual-organize-card" :title="mediaRetrying ? '重试整理记录' : '手动整理'">
      <v-card-text class="dialog-stack manual-organize-body">
        <div class="manual-source-path">
          <span class="manual-source-label">{{ manualOrganizeProgress?.current_file ? '当前文件' : '整理目标' }}</span>
          {{ manualOrganizeProgress?.current_file || targetLabel }}
        </div>
        <div role="status">{{ manualOrganizeProgress?.stage || '正在提交整理任务' }}</div>
        <v-progress-linear
          color="primary"
          :indeterminate="!manualOrganizeProgress?.total_files || manualOrganizeProgress.total_files === 1"
          :max="manualOrganizeProgress?.total_files || 1"
          :model-value="manualOrganizeProgress?.completed_files || 0"
          aria-label="整理进度"
        />
        <div v-if="manualOrganizeProgress?.total_files" class="text-body-2">
          已处理 {{ manualOrganizeProgress.completed_files }} / {{ manualOrganizeProgress.total_files }} 个文件
          <span v-if="manualOrganizeProgress.ai_chunks"> · AI 已返回 {{ manualOrganizeProgress.ai_chunks }} 个片段</span>
        </div>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn color="primary" variant="tonal" @click="backgroundManualOrganize">后台处理</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped src="../styles/management-dialog.css"></style>
