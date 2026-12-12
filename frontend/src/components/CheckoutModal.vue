<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { RoomItem } from '../types/models'
import { formatMoney } from '../utils/format'
import AppIcon from './AppIcon.vue'
import ModalDialog from './ModalDialog.vue'

const props = defineProps<{
  open: boolean
  room: RoomItem | null
}>()

const emit = defineEmits<{
  close: []
  submit: [payload: { roomId: number; checkoutDate: string; deductionAmount: number; deductionNote: string }]
}>()

const checkoutDate = ref(new Date().toISOString().slice(0, 10))
const deduct = ref(0)
const deductNote = ref('末期水电/卫生扣款')

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      checkoutDate.value = new Date().toISOString().slice(0, 10)
      deduct.value = 0
      deductNote.value = '末期水电/卫生扣款'
    }
  }
)

const refund = computed(() => {
  if (!props.room) return 0
  return +(props.room.deposit - props.room.unpaid - (Number(deduct.value) || 0)).toFixed(2)
})

function onConfirm() {
  if (!props.room) return
  emit('submit', {
    roomId: props.room.id,
    checkoutDate: checkoutDate.value,
    deductionAmount: Number(deduct.value) || 0,
    deductionNote: deductNote.value.trim(),
  })
}
</script>

<template>
  <ModalDialog
    :open="open"
    :title="room ? `办理退租结算 · ${room.room_no} 室 ${room.tenant_name}` : '办理退租结算'"
    @close="emit('close')"
  >
    <template v-if="room">
      <div class="note note--amber">
        <AppIcon name="alert" />
        <span>退租后房间会变成空置，历史账单和租客名字会永久完整保留，不会丢失。</span>
      </div>

      <dl class="facts">
        <div class="fact">
          <dt>原收押金</dt>
          <dd>{{ formatMoney(room.deposit) }}</dd>
        </div>
        <div class="fact">
          <dt>未结清尚欠</dt>
          <dd style="color: var(--red-600)">{{ formatMoney(room.unpaid) }}</dd>
        </div>
      </dl>

      <div class="form-grid">
        <div class="field">
          <label for="chkDate">退租日期</label>
          <input id="chkDate" v-model="checkoutDate" type="date" />
        </div>
        <div class="field">
          <label for="chkDeduct">末期水电 / 卫生保洁扣款（元）</label>
          <input id="chkDeduct" v-model.number="deduct" type="number" step="0.01" />
        </div>
      </div>

      <div class="field">
        <label for="chkNote">扣款说明（可选）</label>
        <input id="chkNote" v-model="deductNote" type="text" placeholder="如：保洁费、钥匙扣款" />
      </div>

      <div class="result-box">
        <span class="lbl">{{ refund >= 0 ? '押金抵扣后，应退给租客' : '押金不够抵扣，租客还需补交' }}</span>
        <span class="val" :style="{ color: refund >= 0 ? 'var(--teal-700)' : 'var(--red-600)' }">
          {{ formatMoney(Math.abs(refund)) }}
        </span>
      </div>
    </template>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">取消</button>
      <button type="button" class="btn btn-danger-soft btn-lg" @click="onConfirm">确认退租并置为空置</button>
    </template>
  </ModalDialog>
</template>
