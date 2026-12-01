<script setup lang="ts">
import { useWorkspace } from '../workspace'

const { libraryDeleteTrack, libraryDeleteDialog, libraryDeleting, deleteLibraryTrack } =
  useWorkspace()
</script>

<template>
  <v-dialog
    v-model="libraryDeleteDialog"
    :persistent="libraryDeleting"
    max-width="480"
    scrollable
    class="library-delete-dialog"
  >
    <v-card class="library-delete-card">
      <v-card-title class="library-delete-heading">删除音乐库歌曲</v-card-title>
      <v-card-text>
        <p>将永久删除音乐库中《{{ libraryDeleteTrack?.title }}》的文件。</p>
        <p class="mt-2 library-delete-warning">
          歌单里的曲目会保留。此操作不可恢复。
        </p>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn
          variant="text"
          :disabled="libraryDeleting"
          @click="libraryDeleteDialog = false"
          >取消</v-btn
        >
        <v-btn
          color="error"
          variant="flat"
          :loading="libraryDeleting"
          @click="deleteLibraryTrack"
          >删除</v-btn
        >
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped>
.library-delete-heading {
  padding: 20px 24px;
  border-bottom: 1px solid var(--mp-border);
  font-size: 18px;
  font-weight: 600;
  white-space: normal;
}
.library-delete-card > .v-card-text {
  padding: 20px 24px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}
.library-delete-warning {
  color: var(--mp-text-muted);
}
.library-delete-card > .v-card-actions {
  padding: 12px 20px;
  border-top: 1px solid var(--mp-border);
}
@media (max-width: 600px) {
  .library-delete-dialog :deep(.v-overlay__content) {
    width: calc(100% - 24px);
    max-width: calc(100% - 24px);
    margin: 12px;
  }
  .library-delete-heading {
    padding: 18px 16px;
  }
  .library-delete-card.v-card > .v-card-text {
    padding: 16px;
  }
}
</style>
