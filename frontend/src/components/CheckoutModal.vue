<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api } from '../api/bridge'
import type { CheckoutPreview, RoomItem } from '../types/models'
import { formatMoney } from '../utils/format'
import AppIcon from './AppIcon.vue'
import ModalDialog from './ModalDialog.vue'

const props = defineProps<{
  open: boolean
  room: RoomItem | null
}>()

const emit = defineEmits<{
  close: []
  submit: [
    payload: {
      roomId: number
      checkoutDate: string
      water: number | null
      hotWater: number | null
      electric: number | null
      deductionAmount: number
      deductionNote: string
    },
  ]
}>()

const checkoutDate = ref(new Date().toISOString().slice(0, 10))
const water = ref<number | null>(null)
const hotWater = ref<number | null>(null)
const electric = ref<number | null>(null)
const deduct = ref(0)
const deductNote = ref('末期水电/卫生扣款')

const serverPreview = ref<CheckoutPreview | null>(null)
const previewError = ref('')
let previewSeq = 0

function parseOptNum(v: number | string | null): number | null {
  if (v === null || v === '' || Number.isNaN(Number(v))) return null
  return Number(v)
}

async function refreshPreview() {
  if (!props.open || !props.room) return
  const seq = ++previewSeq
  previewError.value = ''
  try {
    const res = await api.previewCheckout(props.room.id, {
      checkout_date: checkoutDate.value,
      water: parseOptNum(water.value),
      hot_water: parseOptNum(hotWater.value),
      electric: parseOptNum(electric.value),
      deduction_amount: Number(deduct.value) || 0,
      deduction_note: deductNote.value.trim(),
    })
    if (seq === previewSeq) {
      serverPreview.value = res
    }
  } catch (err) {
    if (seq === previewSeq) {
      serverPreview.value = null
      previewError.value = err instanceof Error ? err.message : '计算退租结算失败'
    }
  }
}

watch(
  () => [props.open, props.room?.id],
  ([isOpen]) => {
    if (isOpen && props.room) {
      checkoutDate.value = new Date().toISOString().slice(0, 10)
      water.value = props.room.cold_reading
      hotWater.value = props.room.hot_reading
      electric.value = props.room.elec_reading
      deduct.value = 0
      deductNote.value = '末期水电/卫生扣款'
      serverPreview.value = null
      previewError.value = ''
      refreshPreview()
    }
  }
)

watch([checkoutDate, water, hotWater, electric, deduct], () => {
  if (props.open && props.room) {
    refreshPreview()
  }
})

const refund = computed(() => {
  if (serverPreview.value) return serverPreview.value.refund_amount
  if (!props.room) return 0
  return +(props.room.deposit - props.room.unpaid - (Number(deduct.value) || 0)).toFixed(2)
})

const utilityTotal = computed(() => {
  const p = serverPreview.value
  if (!p) return 0
  return +(p.water_fee + p.hot_water_fee + p.electric_fee).toFixed(2)
})

function onConfirm() {
  if (!props.room || previewError.value) return
  emit('submit', {
    roomId: props.room.id,
    checkoutDate: checkoutDate.value,
    water: parseOptNum(water.value),
    hotWater: parseOptNum(hotWater.value),
    electric: parseOptNum(electric.value),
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
          <dd>{{ formatMoney(serverPreview?.deposit ?? room.deposit) }}</dd>
        </div>
        <div class="fact">
          <dt>原有未结欠款</dt>
          <dd style="color: var(--red-600)">{{ formatMoney(room.unpaid) }}</dd>
        </div>
        <template v-if="serverPreview?.create_final">
          <div class="fact">
            <dt>末期房租（{{ serverPreview.rent_start }} 至 {{ serverPreview.rent_end }}）</dt>
            <dd>{{ formatMoney(serverPreview.rent_amount) }}</dd>
          </div>
          <div class="fact">
            <dt>末期水电 + 杂费</dt>
            <dd>{{ formatMoney(utilityTotal + serverPreview.fixed_fee) }}</dd>
          </div>
        </template>
      </dl>

      <div class="form-grid">
        <div class="field">
          <label for="chkDate">退租日期</label>
          <input id="chkDate" v-model="checkoutDate" type="date" />
        </div>
        <div class="field">
          <label for="chkDeduct">卫生保洁 / 物品扣款（元）</label>
          <input id="chkDeduct" v-model.number="deduct" type="number" step="0.01" min="0" />
        </div>
        <div class="field">
          <label for="chkWater">退租冷水表读数（上期 {{ room.cold_reading ?? '无' }}）</label>
          <input id="chkWater" v-model.number="water" type="number" step="0.1" placeholder="不抄可留空" />
        </div>
        <div class="field">
          <label for="chkHot">退租热水表读数（上期 {{ room.hot_reading ?? '无' }}）</label>
          <input id="chkHot" v-model.number="hotWater" type="number" step="0.1" placeholder="不抄可留空" />
        </div>
        <div class="field">
          <label for="chkElec">退租电表读数（上期 {{ room.elec_reading ?? '无' }}）</label>
          <input id="chkElec" v-model.number="electric" type="number" step="0.1" placeholder="不抄可留空" />
        </div>
        <div class="field">
          <label for="chkNote">扣款说明（可选）</label>
          <input id="chkNote" v-model="deductNote" type="text" placeholder="如：保洁费、钥匙扣款" />
        </div>
      </div>

      <div v-if="previewError" class="note note--amber" style="color: var(--red-700)">
        <AppIcon name="alert" />
        <span>{{ previewError }}</span>
      </div>

      <div v-else class="result-box">
        <span class="lbl">{{ refund >= 0 ? '押金抵扣后，应退给租客' : '押金不够抵扣，租客还需补交' }}</span>
        <span class="val" :style="{ color: refund >= 0 ? 'var(--teal-700)' : 'var(--red-600)' }">
          {{ formatMoney(Math.abs(refund)) }}
        </span>
      </div>
    </template>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">取消</button>
      <button
        type="button"
        class="btn btn-danger-soft btn-lg"
        :disabled="Boolean(previewError)"
        @click="onConfirm"
      >
        确认退租并置为空置
      </button>
    </template>
  </ModalDialog>
</template>
