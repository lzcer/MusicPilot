<script setup lang="ts">
import SiteIcon from '../components/SiteIcon.vue'
import { useWorkspace } from '../workspace'

const {
  sites,
  sitesLoading,
  sitesLoadFailed,
  loadSites,
  refreshData,
  draggedSiteId,
  sitePrioritySaving,
  activeConfigMenu,
  openNewSiteDialog,
  editSite,
  startSiteDrag,
  finishSiteDrag,
  dropSite,
  openDeleteSite,
  configMenuKey,
  toggleConfigMenu
} = useWorkspace()
</script>

<template>
  <section class="page-stack sites-page">
    <header class="sites-heading">
      <div class="sites-heading-title">
        <h1>站点</h1>
        <span v-if="sites.length">共 {{ sites.length }} 个站点</span>
      </div>
      <v-btn
        color="primary"
        variant="flat"
        prepend-icon="mdi-plus"
        @click="openNewSiteDialog"
        >新增站点</v-btn
      >
    </header>
    <v-alert v-if="sitesLoadFailed && !sitesLoading" type="error" variant="tonal">
      站点加载失败。
      <v-btn variant="text" @click="refreshData(loadSites)">重试</v-btn>
    </v-alert>
    <v-progress-linear
      v-if="sitesLoading && sites.length"
      indeterminate
      color="primary"
      aria-label="正在刷新站点"
    />
    <v-card v-if="sitesLoading && !sites.length" class="loading-panel" role="status">
      <v-progress-circular indeterminate color="primary" size="34" width="3" aria-hidden="true" />
      <span>正在加载站点</span>
    </v-card>
    <v-card v-else-if="!sites.length && !sitesLoadFailed" class="sites-empty">
      <v-icon icon="mdi-server-network" color="primary" size="32" />
      <span>暂无站点</span>
    </v-card>
    <div v-else-if="sites.length" class="card-grid sites-grid">
      <v-card
        v-for="site in sites"
        :key="site.id || site.name"
        class="config-card site-config-card"
        :class="{
          'site-config-card-dragging': draggedSiteId === site.id,
          'site-config-card-menu-open':
            activeConfigMenu === configMenuKey('site', site.id || '')
        }"
        :draggable="Boolean(site.id) && !sitePrioritySaving"
        @click="editSite(site)"
        @dragend="finishSiteDrag"
        @dragover.prevent
        @dragstart="startSiteDrag(site)"
        @drop.prevent="dropSite(site)"
      >
        <v-card-title class="config-card-title d-flex align-center">
          <div class="site-card-icon">
            <SiteIcon :url="site.base_url" />
          </div>
          <span class="site-card-name">{{ site.name }}</span>
          <v-spacer />
          <v-icon
            class="site-drag-handle"
            icon="mdi-drag-vertical"
            size="small"
            title="拖动排序"
          />
          <div v-if="site.id" class="config-card-menu" @click.stop>
            <v-btn
              icon="mdi-dots-vertical"
              size="small"
              variant="text"
              color="primary"
              :aria-label="`${site.name} 的更多操作`"
              :aria-expanded="
                activeConfigMenu === configMenuKey('site', site.id)
              "
              @click.stop="toggleConfigMenu('site', site.id)"
            />
            <v-card
              v-if="activeConfigMenu === configMenuKey('site', site.id)"
              class="config-card-menu-panel"
              elevation="0"
              @click.stop
            >
              <button
                class="config-card-menu-item"
                type="button"
                @click="openDeleteSite(site)"
              >
                删除
              </button>
            </v-card>
          </div>
        </v-card-title>
        <v-card-text class="site-card-body">
          <div class="site-card-address">{{ site.base_url }}</div>
          <div class="site-card-badges">
            <v-chip
              size="small"
              :color="site.enabled ? 'success' : 'warning'"
              variant="tonal"
            >
              {{ site.enabled ? '启用' : '停用' }}
            </v-chip>
            <v-chip size="small" variant="outlined" class="mp-info-badge"
              >{{ site.max_concurrency }} 并发</v-chip
            >
            <v-chip size="small" variant="outlined" class="mp-info-badge"
              >优先级 {{ site.priority }}</v-chip
            >
            <v-chip
              v-if="site.use_proxy"
              size="small"
              color="primary"
              variant="tonal"
              >代理</v-chip
            >
          </div>
        </v-card-text>
      </v-card>
    </div>
  </section>
</template>

<style scoped>
.sites-page {
  gap: 24px;
}
.sites-heading,
.sites-heading-title {
  display: flex;
  align-items: center;
  gap: 12px;
}
.sites-heading {
  justify-content: space-between;
  gap: 20px;
}
.sites-heading-title {
  flex-wrap: wrap;
}
.sites-heading h1 {
  margin: 0;
  font-size: 26px;
  font-weight: 700;
  letter-spacing: -0.6px;
  line-height: 1.3;
}
.sites-heading-title > span {
  color: var(--mp-text-muted);
  font-size: 13px;
}
.sites-heading > .v-btn {
  flex-shrink: 0;
}
.sites-grid {
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 320px), 1fr));
  gap: 20px;
  align-items: stretch;
}
.site-config-card {
  min-width: 0;
  transition:
    border-color 160ms ease,
    box-shadow 160ms ease;
}
.site-config-card:hover {
  border-color: #c4d5f5;
  box-shadow: 0 4px 16px rgb(32 44 64 / 5%);
}
.site-config-card-menu-open {
  z-index: 50;
}
.config-card-title {
  gap: 12px;
  padding: 20px 20px 0;
  align-items: flex-start !important;
}
.site-card-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 42px;
  height: 42px;
  border-radius: 12px;
  background: var(--mp-primary-soft);
  color: rgb(var(--v-theme-primary));
  flex-shrink: 0;
}
.site-card-name {
  min-width: 0;
  padding-top: 8px;
  font-size: 16px;
  font-weight: 650;
  line-height: 1.6;
  white-space: normal;
  overflow-wrap: anywhere;
}
.config-card-title > .v-spacer {
  min-width: 0;
}
.site-drag-handle {
  flex-shrink: 0;
  margin: 12px -8px 0 0;
  color: var(--mp-text-muted);
}
.config-card-menu {
  flex-shrink: 0;
  margin-top: 4px;
}
.config-card-menu-panel {
  border-radius: 10px;
  min-width: 88px;
  border: 1px solid var(--mp-border);
  box-shadow: 0 8px 24px rgb(32 44 64 / 10%) !important;
  padding: 4px 0;
}
.config-card-menu-item {
  padding: 10px 16px;
}
.site-config-card > .site-card-body {
  padding: 16px 20px 20px;
}
.site-card-address {
  color: var(--mp-text-muted);
  font-size: 13px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}
.site-card-badges {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid var(--mp-border);
}
.sites-empty {
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  gap: 14px;
  min-height: 240px;
  padding: 24px;
  color: var(--mp-text-muted);
  font-size: 13px;
}
@media (max-width: 600px) {
  .sites-page {
    gap: 20px;
  }
  .sites-heading {
    gap: 12px;
  }
  .sites-heading-title {
    gap: 8px;
  }
  .sites-heading-title > span {
    width: 100%;
  }
  .sites-grid {
    gap: 16px;
  }
  .config-card-title {
    gap: 10px;
    padding: 16px 16px 0;
  }
  .site-config-card > .site-card-body {
    padding: 14px 16px 16px;
  }
  .site-card-badges {
    gap: 6px;
    margin-top: 16px;
    padding-top: 14px;
  }
}
@media (prefers-reduced-motion: reduce) {
  .site-config-card {
    transition: none;
  }
}
</style>
