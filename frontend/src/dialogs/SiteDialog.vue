<script setup lang="ts">
import { useWorkspace } from '../workspace'

const { siteDialog, siteTesting, editingSiteId, siteForm, saveSite, testSite } = useWorkspace()
</script>

<template>
  <v-dialog v-model="siteDialog" max-width="820" scrollable>
    <v-card class="site-editor-card">
      <v-card-title class="site-editor-heading">
        <span>{{ editingSiteId ? '编辑站点' : '新增站点' }}</span>
        <v-switch
          v-model="siteForm.enabled"
          class="site-editor-enabled"
          color="primary"
          density="compact"
          hide-details
          inset
          label="启用站点"
        />
      </v-card-title>
      <v-card-text class="dialog-stack">
        <section class="site-editor-section">
          <h2>基本信息</h2>
          <div class="site-editor-grid">
            <v-text-field v-model="siteForm.name" label="站点名称" />
            <v-text-field v-model="siteForm.base_url" label="站点地址" />
          </div>
        </section>
        <section class="site-editor-section">
          <h2>访问认证</h2>
          <v-tabs
            v-model="siteForm.auth_type"
            color="primary"
            grow
            class="site-auth-tabs"
          >
            <v-tab prepend-icon="mdi-cookie" value="cookie">Cookie</v-tab>
            <v-tab prepend-icon="mdi-api" value="api_key">API Key</v-tab>
          </v-tabs>
          <v-window v-model="siteForm.auth_type">
            <v-window-item value="cookie">
              <v-textarea
                v-model="siteForm.cookie"
                class="mt-3"
                label="Cookie"
                rows="3"
                @update:focused="
                  (focused) => {
                    if (!focused) siteForm.cookie = siteForm.cookie.trim()
                  }
                "
              />
            </v-window-item>
            <v-window-item value="api_key">
              <v-text-field
                v-model="siteForm.api_key"
                autocomplete="new-password"
                class="mt-3"
                hint="M-Team 可在用户控制面板的实验室页面获取 API Key"
                label="API Key"
                persistent-hint
                type="password"
              />
            </v-window-item>
          </v-window>
          <v-text-field v-model="siteForm.user_agent" label="User-Agent" />
        </section>
        <section class="site-editor-section">
          <h2>运行配置</h2>
          <div class="site-editor-grid">
            <v-text-field
              v-model.number="siteForm.priority"
              label="优先级（数字越小越靠前）"
              type="number"
              min="0"
            />
            <v-text-field
              v-model.number="siteForm.max_concurrency"
              label="最大并发"
              type="number"
            />
          </div>
          <div class="site-editor-switches">
            <v-switch
              v-model="siteForm.use_proxy"
              color="primary"
              density="compact"
              hide-details
              inset
              label="使用系统代理"
            />
          </div>
        </section>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" @click="siteDialog = false">取消</v-btn>
        <v-btn
          :loading="siteTesting"
          color="primary"
          variant="tonal"
          @click="testSite"
          >测试</v-btn
        >
        <v-btn color="primary" variant="flat" @click="saveSite">保存</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped>
.site-editor-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 22px 24px;
  border-bottom: 1px solid var(--mp-border);
  font-size: 20px;
  flex-shrink: 0;
}
.site-editor-enabled {
  flex: 0 0 auto;
}
.site-editor-enabled :deep(.v-label) {
  font-size: 13px;
}
.site-editor-card > .dialog-stack {
  padding: 24px;
  gap: 24px;
}
.site-editor-section {
  min-width: 0;
}
.site-editor-section h2 {
  margin: 0 0 16px;
  font-size: 14px;
  font-weight: 650;
}
.site-editor-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 16px;
}
.site-auth-tabs {
  border: 1px solid var(--mp-border);
  border-radius: 10px;
  background: var(--mp-surface-soft);
}
.site-auth-tabs :deep(.v-tab--selected) {
  background: var(--mp-primary-soft);
}
.site-editor-section > .v-window {
  margin-bottom: 16px;
}
.site-editor-switches {
  display: grid;
  grid-template-columns: 1fr;
  gap: 8px 16px;
  padding: 12px 16px;
  border: 1px solid var(--mp-border);
  border-radius: 10px;
  background: var(--mp-surface-soft);
}
.site-editor-switches :deep(.v-label) {
  font-size: 13px;
}
.site-editor-card > .v-card-actions {
  padding: 14px 24px;
  border-top: 1px solid var(--mp-border);
}
@media (max-width: 600px) {
  .site-editor-heading {
    padding: 20px 16px;
    font-size: 18px;
  }
  .site-editor-card > .dialog-stack {
    padding: 20px 16px;
    gap: 20px;
  }
  .site-editor-grid,
  .site-editor-switches {
    grid-template-columns: 1fr;
  }
  .site-editor-card > .v-card-actions {
    padding: 12px 16px;
    gap: 4px;
  }
}
</style>
