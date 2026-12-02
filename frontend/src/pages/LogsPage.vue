<script setup lang="ts">
import { useWorkspace } from '../workspace'

const {
  refreshData,
  LOG_LEVEL_OPTIONS,
  logsLoading,
  logsLoadFailed,
  logPaused,
  logLevel,
  logQuery,
  debugLoggingEnabled,
  debugLoggingLoading,
  filteredLogs,
  loadLogs,
  setDebugLoggingEnabled,
  formatTime,
  logColor
} = useWorkspace()
</script>

<template>
  <section class="page-stack logs-page">
    <header class="logs-heading">
      <div class="logs-heading-title">
        <h1>日志</h1>
        <v-chip
          size="small"
          :color="logPaused ? 'warning' : 'success'"
          variant="tonal"
          >{{ logPaused ? '已暂停' : '实时更新' }}</v-chip
        >
      </div>
    </header>
    <v-card class="logs-panel">
      <v-card-text class="log-toolbar">
        <v-select
          v-model="logLevel"
          :items="LOG_LEVEL_OPTIONS"
          label="最低级别"
          hide-details
          class="log-level"
        />
        <v-switch
          :model-value="debugLoggingEnabled"
          :loading="debugLoggingLoading"
          :disabled="debugLoggingLoading"
          color="primary"
          density="compact"
          hide-details
          inset
          label="记录 DEBUG"
          class="log-debug-switch"
          @update:model-value="setDebugLoggingEnabled"
        />
        <v-text-field
          v-model="logQuery"
          label="搜索日志"
          class="log-search"
          prepend-inner-icon="mdi-magnify"
          hide-details
        />
        <v-btn
          :prepend-icon="logPaused ? 'mdi-play' : 'mdi-pause'"
          color="primary"
          variant="tonal"
          @click="logPaused = !logPaused"
        >
          {{ logPaused ? '继续' : '暂停' }}
        </v-btn>
        <v-btn
          prepend-icon="mdi-refresh"
          :loading="logsLoading"
          color="primary"
          variant="tonal"
          @click="refreshData(loadLogs)"
        >
          刷新
        </v-btn>
      </v-card-text>
      <div class="log-list" role="region" aria-label="日志内容" tabindex="0">
        <div v-if="logsLoading && !filteredLogs.length" class="logs-empty" role="status">
          <v-progress-circular indeterminate color="primary" size="32" width="3" aria-hidden="true" />
          <span>正在加载日志</span>
        </div>
        <div v-else-if="!filteredLogs.length" class="logs-empty">
          <v-icon icon="mdi-text-box-search-outline" size="32" color="primary" />
          <span>{{ logsLoadFailed ? '日志加载失败，请刷新重试。' : '暂无日志' }}</span>
        </div>
        <div
          v-for="entry in filteredLogs"
          :key="`${entry.timestamp}-${entry.message}`"
          class="log-line"
        >
          <span class="log-time">{{ formatTime(entry.timestamp) }}</span>
          <v-chip
            :color="logColor(entry.level)"
            size="x-small"
            variant="tonal"
            >{{ entry.level }}</v-chip
          >
          <span class="log-category">{{ entry.category }}</span>
          <span class="log-message">{{ entry.message }}</span>
        </div>
      </div>
    </v-card>
  </section>
</template>

<style scoped src="../styles/logs-page.css"></style>
