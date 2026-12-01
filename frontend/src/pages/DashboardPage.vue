<script setup lang="ts">
import { useWorkspace } from '../workspace'

const {
  refreshData,
  dashboard,
  dashboardLoading,
  systemForm,
  dashboardMetricCards,
  loadDashboard,
  openSystemTasks,
  progressPercent,
  formatOptionalTime,
  downloadStatusText,
  downloadStatusColor,
  mediaStatusColor,
  mediaStatusText,
  mediaOperationTypeText,
  displayRelativePath
} = useWorkspace()
</script>

<template>
  <section class="dashboard-page">
    <header class="dashboard-heading">
      <div>
        <h1>曲库概览</h1>
        <p>音乐收藏与自动化任务的最新动态</p>
      </div>
      <div class="dashboard-heading-actions">
        <span v-if="dashboard?.library.last_synced_at" class="dashboard-sync-time">
          曲库同步 {{ formatOptionalTime(dashboard.library.last_synced_at) }}
        </span>
        <v-btn
          prepend-icon="mdi-refresh"
          variant="tonal"
          color="primary"
          :loading="dashboardLoading"
          @click="refreshData(loadDashboard)"
        >
          刷新
        </v-btn>
      </div>
    </header>

    <div v-if="dashboardLoading && !dashboard" class="loading-panel">
      <v-progress-circular indeterminate color="primary" size="34" width="3" />
      <span>正在加载仪表盘</span>
    </div>

    <template v-else-if="dashboard">
      <div class="dashboard-metric-grid">
        <v-card
          v-for="metric in dashboardMetricCards"
          :key="metric.title"
          class="dashboard-metric-card"
        >
          <div class="dashboard-metric-title">
            <span>{{ metric.title }}</span>
            <v-tooltip v-if="metric.help" location="top" max-width="320" open-on-click>
              <template #activator="{ props }">
                <v-icon
                  v-bind="props"
                  class="dashboard-metric-help"
                  icon="mdi-information-outline"
                  size="16"
                  tabindex="0"
                  :aria-label="`${metric.title}说明`"
                />
              </template>
              {{ metric.help }}
            </v-tooltip>
            <v-tooltip v-if="metric.error" location="top" max-width="320" open-on-click>
              <template #activator="{ props }">
                <v-icon
                  v-bind="props"
                  color="error"
                  icon="mdi-alert-circle"
                  size="18"
                  tabindex="0"
                  :aria-label="`${metric.title}错误详情`"
                />
              </template>
              {{ metric.error }}
            </v-tooltip>
            <v-icon
              class="dashboard-metric-icon"
              :color="metric.color"
              :icon="metric.icon"
              size="22"
            />
          </div>
          <div class="dashboard-metric-value">{{ metric.value }}</div>
          <div v-if="metric.subtitleLines?.length" class="dashboard-metric-subtitle">
            <div v-for="line in metric.subtitleLines" :key="line">{{ line }}</div>
          </div>
          <div v-else class="dashboard-metric-subtitle">{{ metric.subtitle }}</div>
        </v-card>
      </div>

      <div class="dashboard-panel-grid">
        <v-card class="dashboard-panel dashboard-downloads">
          <header class="dashboard-panel-title">
            <h2>最近下载</h2>
            <v-chip size="small" color="warning" variant="tonal">
              活跃 {{ dashboard.downloads.active }}
            </v-chip>
          </header>
          <ul v-if="dashboard.downloads.recent.length" class="dashboard-recent-list">
            <li
              v-for="item in dashboard.downloads.recent"
              :key="item.id || item.name"
              class="dashboard-download-row"
            >
              <div class="dashboard-item-heading">
                <span class="dashboard-file-icon"><v-icon icon="mdi-download" size="21" /></span>
                <h3>{{ item.name }}</h3>
                <v-chip :color="downloadStatusColor(item.state)" size="small" variant="tonal">
                  {{ downloadStatusText(item.state) }}
                </v-chip>
              </div>
              <v-progress-linear
                :model-value="progressPercent(item.progress)"
                :aria-label="`${item.name}下载进度`"
                color="primary"
                height="4"
                rounded
                class="dashboard-download-progress"
              />
              <div class="dashboard-progress-caption">
                <span>{{ formatOptionalTime(item.updated_at) }}</span>
                <span>{{ progressPercent(item.progress) }}%</span>
              </div>
            </li>
          </ul>
          <div v-else class="dashboard-empty">
            <v-icon icon="mdi-download" size="28" />
            <span>暂无下载任务</span>
          </div>
        </v-card>

        <v-card class="dashboard-panel dashboard-health">
          <header class="dashboard-panel-title">
            <h2>队列健康</h2>
            <v-icon icon="mdi-timeline-clock-outline" size="21" color="primary" />
          </header>
          <p class="dashboard-panel-note">点击状态查看任务列表</p>
          <div class="dashboard-health-grid">
            <button class="dashboard-health-card" type="button" @click="openSystemTasks('RUNNING')">
              <span class="dashboard-health-label">运行中 <v-icon icon="mdi-chevron-right" size="16" /></span>
              <span class="dashboard-health-value">{{ dashboard.tasks.running }}</span>
            </button>
            <button class="dashboard-health-card" type="button" @click="openSystemTasks('WAIT')">
              <span class="dashboard-health-label">等待中 <v-icon icon="mdi-chevron-right" size="16" /></span>
              <span class="dashboard-health-value">{{ dashboard.tasks.waiting }}</span>
            </button>
            <button
              class="dashboard-health-card"
              :class="{ 'dashboard-health-card--error': dashboard.tasks.failed > 0 }"
              type="button"
              @click="openSystemTasks('FAILED')"
            >
              <span class="dashboard-health-label">失败 <v-icon icon="mdi-chevron-right" size="16" /></span>
              <span class="dashboard-health-value">{{ dashboard.tasks.failed }}</span>
            </button>
            <button
              class="dashboard-health-card"
              :class="{ 'dashboard-health-card--warning': dashboard.tasks.slow > 0 }"
              type="button"
              @click="openSystemTasks('SLOW')"
            >
              <span class="dashboard-health-label">耗时异常 <v-icon icon="mdi-chevron-right" size="16" /></span>
              <span class="dashboard-health-value">{{ dashboard.tasks.slow }}</span>
            </button>
          </div>
          <div class="dashboard-status-row">
            <v-chip color="success" variant="tonal">
              已在库 {{ dashboard.playlists.existing_tracks }}
            </v-chip>
            <v-chip color="error" variant="tonal">
              歌单失败 {{ dashboard.playlists.failed_tracks }}
            </v-chip>
            <v-chip color="warning" variant="tonal">
              下载失败 {{ dashboard.downloads.failed }}
            </v-chip>
            <v-chip color="info" variant="tonal">
              近 7 天整理 {{ dashboard.media.recent_7d }}
            </v-chip>
          </div>
        </v-card>

        <v-card class="dashboard-panel dashboard-media">
          <header class="dashboard-panel-title">
            <h2>最近整理</h2>
          </header>
          <ul v-if="dashboard.media.recent.length" class="dashboard-recent-list">
            <li
              v-for="item in dashboard.media.recent"
              :key="item.id"
              class="dashboard-media-row"
            >
              <span class="dashboard-file-icon">
                <v-icon icon="mdi-file-music-outline" size="22" />
              </span>
              <div class="dashboard-media-copy">
                <h3>
                  {{ item.title || displayRelativePath(item.source_path, systemForm.scraping.source_directory) }}
                </h3>
                <p>{{ item.artist || '-' }} / {{ formatOptionalTime(item.updated_at) }}</p>
              </div>
              <div class="dashboard-chip-stack">
                <v-chip size="small" variant="outlined" class="mp-info-badge">
                  {{ mediaOperationTypeText(item.operation_type) }}
                </v-chip>
                <v-chip :color="mediaStatusColor(item.status)" size="small" variant="tonal">
                  {{ mediaStatusText(item.status) }}
                </v-chip>
              </div>
            </li>
          </ul>
          <div v-else class="dashboard-empty">
            <v-icon icon="mdi-file-music-outline" size="28" />
            <span>暂无整理记录</span>
          </div>
        </v-card>
      </div>
    </template>
  </section>
</template>

<style scoped>
.dashboard-page {
  container-type: inline-size;
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.dashboard-heading,
.dashboard-heading-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.dashboard-heading h1 {
  margin: 0;
  font-size: 26px;
  font-weight: 700;
  letter-spacing: -0.6px;
  line-height: 1.3;
}

.dashboard-heading p {
  margin: 8px 0 0;
  color: var(--mp-text-muted);
  font-size: 13px;
}

.dashboard-sync-time {
  color: var(--mp-text-muted);
  font-size: 12px;
}

.dashboard-metric-grid {
  display: grid;
  grid-template-columns: repeat(12, minmax(0, 1fr));
  gap: 12px;
}

.dashboard-metric-card {
  grid-column: span 3;
  min-width: 0;
  padding: 18px 20px;
}

.dashboard-metric-title {
  display: flex;
  align-items: center;
  gap: 5px;
  color: var(--mp-text-muted);
  font-size: 13px;
  line-height: 20px;
}

.dashboard-metric-help {
  color: var(--mp-text-muted);
  flex: none;
}

.dashboard-metric-icon {
  flex: none;
  margin-left: auto;
}

.dashboard-metric-value {
  margin-block: 12px 6px;
  font-size: 30px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.8px;
  line-height: 1.25;
  overflow-wrap: anywhere;
}

.dashboard-metric-subtitle {
  color: var(--mp-text-muted);
  font-size: 12px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.dashboard-metric-card:nth-child(n + 5) {
  display: grid;
  grid-template-columns: 1fr auto;
  grid-column: span 4;
  align-items: center;
  gap: 5px 12px;
  padding-block: 16px;
}

.dashboard-metric-card:nth-child(n + 5) .dashboard-metric-title {
  justify-content: flex-start;
}

.dashboard-metric-card:nth-child(n + 5) .dashboard-metric-icon {
  margin-left: 4px;
}

.dashboard-metric-card:nth-child(n + 5) .dashboard-metric-value {
  grid-column: 2;
  grid-row: 1 / 3;
  margin: 0;
  font-size: 26px;
}

.dashboard-panel-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) minmax(300px, 1fr);
  grid-template-areas: 'downloads health' 'media media';
  align-items: start;
  gap: 18px;
}

.dashboard-downloads {
  grid-area: downloads;
}

.dashboard-media {
  grid-area: media;
}

.dashboard-health {
  grid-area: health;
}

.dashboard-panel {
  min-width: 0;
}

.dashboard-panel-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 62px;
  padding: 18px 20px;
}

.dashboard-panel-title h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 650;
}

.dashboard-recent-list {
  list-style: none;
  padding: 0;
  margin: 0;
}

.dashboard-download-row,
.dashboard-media-row {
  padding: 16px 20px;
  border-top: 1px solid var(--mp-border);
}

.dashboard-item-heading {
  display: flex;
  align-items: center;
  gap: 12px;
}

.dashboard-item-heading h3,
.dashboard-media-copy h3 {
  min-width: 0;
  flex: 1;
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.dashboard-item-heading > .v-chip {
  flex: none;
}

.dashboard-file-icon {
  display: grid;
  place-items: center;
  flex: none;
  width: 36px;
  height: 40px;
  background: var(--mp-surface-soft);
  border-radius: 8px;
  color: var(--mp-text-muted);
}

.dashboard-download-progress {
  margin-block: 14px 8px;
}

.dashboard-progress-caption {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  color: var(--mp-text-muted);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.dashboard-media-row {
  display: flex;
  align-items: center;
  gap: 12px;
}

.dashboard-media-copy {
  flex: 1;
  min-width: 0;
}

.dashboard-media-copy p {
  margin: 4px 0 0;
  color: var(--mp-text-muted);
  font-size: 12px;
  overflow-wrap: anywhere;
}

.dashboard-chip-stack {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
}

.dashboard-panel-note {
  margin: -8px 20px 16px;
  color: var(--mp-text-muted);
  font-size: 12px;
}

.dashboard-health-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  padding: 0 20px 18px;
}

.dashboard-health-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  border: 1px solid var(--mp-border);
  border-radius: 10px;
  background: var(--mp-surface-soft);
  padding: 12px 14px;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.dashboard-health-card:hover {
  background: var(--mp-primary-soft);
  border-color: #b8ccf6;
}

.dashboard-health-card:focus-visible,
.dashboard-metric-title .v-icon:focus-visible {
  outline: 2px solid rgb(var(--v-theme-primary));
  outline-offset: 3px;
}

.dashboard-health-value {
  font-size: 28px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
}

.dashboard-health-label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  gap: 4px;
  color: var(--mp-text-muted);
  font-size: 12px;
}

.dashboard-health-card--error .dashboard-health-value {
  color: rgb(var(--v-theme-error));
}

.dashboard-health-card--warning .dashboard-health-value {
  color: rgb(var(--v-theme-warning));
}

.dashboard-status-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 18px 20px;
  border-top: 1px solid var(--mp-border);
}

.dashboard-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  min-height: 180px;
  padding: 24px;
  border-top: 1px solid var(--mp-border);
  color: var(--mp-text-muted);
  font-size: 13px;
}

@container (max-width: 760px) {
  .dashboard-heading-actions {
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 8px;
  }

  .dashboard-metric-card {
    grid-column: span 6;
  }

  .dashboard-metric-card:nth-child(n + 5) {
    grid-column: span 12;
  }

  .dashboard-panel-grid {
    grid-template-columns: minmax(0, 1fr);
    grid-template-areas: 'downloads' 'health' 'media';
  }
}

@container (max-width: 420px) {
  .dashboard-heading {
    flex-wrap: wrap;
  }

  .dashboard-heading-actions {
    width: 100%;
    justify-content: space-between;
  }

  .dashboard-metric-card {
    padding: 14px;
  }

  .dashboard-metric-value {
    font-size: 25px;
  }

  .dashboard-metric-title {
    flex-wrap: wrap;
  }

  .dashboard-metric-icon {
    display: none;
  }

  .dashboard-panel-title,
  .dashboard-download-row,
  .dashboard-media-row {
    padding-inline: 16px;
  }

  .dashboard-item-heading {
    flex-wrap: wrap;
  }

  .dashboard-item-heading h3 {
    flex-basis: calc(100% - 48px);
  }

  .dashboard-item-heading > .v-chip {
    margin-left: 48px;
  }

  .dashboard-media-row {
    flex-wrap: wrap;
  }

  .dashboard-chip-stack {
    width: 100%;
    justify-content: flex-start;
    padding-left: 48px;
  }
}
</style>
