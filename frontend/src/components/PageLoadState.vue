<script setup lang="ts">
defineProps<{ title: string; failed?: boolean }>()

function reload() {
  window.location.reload()
}
</script>

<template>
  <section class="page-load-state" :aria-busy="!failed">
    <h1>{{ title }}</h1>
    <v-alert v-if="failed" type="warning" variant="tonal" role="alert">
      页面资源加载失败，请检查网络后重试。
      <v-btn variant="text" @click="reload">重新加载</v-btn>
    </v-alert>
    <div v-else class="page-load-placeholder" role="status">
      <v-progress-linear indeterminate color="primary" rounded />
      <span>正在加载页面</span>
    </div>
  </section>
</template>

<style scoped>
.page-load-state h1 {
  margin: 0 0 24px;
  font-size: 26px;
}
.page-load-placeholder {
  display: grid;
  gap: 20px;
  padding: 24px;
  border: 1px solid var(--mp-border);
  border-radius: 12px;
  background: rgb(var(--v-theme-surface));
  color: var(--mp-text-muted);
  font-size: 14px;
}
</style>
