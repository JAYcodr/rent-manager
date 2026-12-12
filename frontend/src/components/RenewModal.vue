<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { RoomItem } from '../types/models'
import { addMonthsIso } from '../utils/format'
import AppIcon from './AppIcon.vue'
import ModalDialog from './ModalDialog.vue'

const props = defineProps<{
  open: boolean
  room: RoomItem | null
}>()

const emit = defineEmits<{
  close: []
  submit: [payload: { roomId: number; months: number }]
}>()

const months = ref(12)

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) months.value = 12
  }
)

const newEndDate = computed(() => {
  const base = props.room?.end_date || new Date().toISOString().slice(0, 10)
  return addMonthsIso(base, months.value)
})

function onConfirm() {
  if (!props.room) return
  emit('submit', { roomId: props.room.id, months: months.value })
}
</script>

<template>
  <ModalDialog
    :open="open"
    :title="room ? `一键续签 · ${room.room_no} 室 ${room.tenant_name}` : '一键续签合同'"
    @close="emit('close')"
  >
    <template v-if="room">
      <div class="note note--teal">
        <AppIcon name="info" />
        <span>一键续签只拉长合同到期日，不会改动月租金、押金和以前的旧账单。</span>
      </div>

      <div class="field">
        <label for="renMonths">续签多久？</label>
        <select id="renMonths" v-model.number="months">
          <option :value="12">续签 1 年（12 个月）</option>
          <option :value="6">续签半年（6 个月）</option>
          <option :value="3">续签 1 季度（3 个月）</option>
        </select>
      </div>

      <dl class="facts">
        <div class="fact">
          <dt>原到期日</dt>
          <dd>{{ room.end_date || '未设置（从今天起算）' }}</dd>
        </div>
        <div class="fact">
          <dt>续签后新到期日</dt>
          <dd style="color: var(--teal-700)">{{ newEndDate }}</dd>
        </div>
      </dl>
    </template>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">取消</button>
      <button type="button" class="btn btn-primary btn-lg" @click="onConfirm">
        <AppIcon name="check" />确认续签
      </button>
    </template>
  </ModalDialog>
</template>
