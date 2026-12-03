<template>
  <span ref="textElement" class="truncated-table-cell">
    {{ value }}
    <v-tooltip
      :model-value="tooltipOpen"
      activator="parent"
      location="top"
      max-width="640"
      @update:model-value="setTooltipOpen"
    >
      <span class="truncated-table-tooltip">{{ tooltip ?? value }}</span>
    </v-tooltip>
  </span>
</template>

<script setup lang="ts">
import { ref } from 'vue'

const props = defineProps<{
  value: string
  tooltip?: string
  overflowOnly?: boolean
}>()

const textElement = ref<HTMLElement | null>(null)
const tooltipOpen = ref(false)

function setTooltipOpen(open: boolean) {
  const element = textElement.value
  const isOverflowing = element !== null && element.scrollWidth > element.clientWidth
  tooltipOpen.value = open && (!props.overflowOnly || isOverflowing)
}
</script>

<style scoped>
.truncated-table-cell {
  display: block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.truncated-table-tooltip {
  overflow-wrap: anywhere;
  white-space: pre-line;
}
</style>
