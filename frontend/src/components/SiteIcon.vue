<script setup lang="ts">
import { computed, ref, watch } from 'vue'

const props = defineProps<{ url: string }>()
const loaded = ref(false)
const failed = ref(false)
const iconUrl = computed(() => {
  try {
    const url = new URL(props.url.trim())
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return ''
    return new URL('/favicon.ico', url.origin).href
  } catch {
    return ''
  }
})

watch(iconUrl, () => {
  loaded.value = false
  failed.value = false
})
</script>

<template>
  <span class="site-icon" aria-hidden="true">
    <v-icon v-if="!loaded || failed || !iconUrl" icon="mdi-server-network" size="22" />
    <img
      v-if="iconUrl && !failed"
      :class="{ 'is-loaded': loaded }"
      :key="iconUrl"
      :src="iconUrl"
      alt=""
      width="24"
      height="24"
      loading="lazy"
      decoding="async"
      referrerpolicy="no-referrer"
      :draggable="false"
      @load="loaded = true"
      @error="failed = true"
    />
  </span>
</template>

<style scoped>
.site-icon {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
}
.site-icon img {
  position: absolute;
  inset: 0;
  display: block;
  object-fit: contain;
  opacity: 0;
}
.site-icon img.is-loaded {
  opacity: 1;
}
</style>
