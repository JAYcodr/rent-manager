<script setup lang="ts">
import AppIcon from './AppIcon.vue'
import ModalDialog from './ModalDialog.vue'

defineProps<{
  open: boolean
  title: string
  message: string
  confirmText?: string
  danger?: boolean
}>()

const emit = defineEmits<{
  close: []
  confirm: []
}>()
</script>

<template>
  <ModalDialog :open="open" :title="title" @close="emit('close')">
    <div class="note" :class="danger ? 'note--amber' : 'note--teal'">
      <AppIcon :name="danger ? 'alert' : 'info'" />
      <span>{{ message }}</span>
    </div>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">取消</button>
      <button
        type="button"
        class="btn btn-lg"
        :class="danger ? 'btn-danger-soft' : 'btn-primary'"
        @click="emit('confirm')"
      >
        {{ confirmText || '确认继续' }}
      </button>
    </template>
  </ModalDialog>
</template>
