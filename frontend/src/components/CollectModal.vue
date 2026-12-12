<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { BillItem } from '../types/models'
import { formatMoney } from '../utils/format'
import AppIcon from './AppIcon.vue'
import ModalDialog from './ModalDialog.vue'

const props = defineProps<{
  open: boolean
  bill: BillItem | null
}>()

const emit = defineEmits<{
  close: []
  submit: [payload: { billId: number; amount: number; waiveAmount: number; advanceNextPay: boolean }]
}>()

const amount = ref(0)
const waive = ref(0)
const advance = ref(true)

watch(
  () => props.bill,
  (b) => {
    if (!b) return
    amount.value = +b.outstanding.toFixed(2)
    waive.value = 0
    advance.value = true
  },
  { immediate: true }
)

const remainAfter = computed(() => {
  if (!props.bill) return 0
  return Math.max(0, +(props.bill.outstanding - (Number(amount.value) || 0) - (Number(waive.value) || 0)).toFixed(2))
})

function fillFull() {
  if (!props.bill) return
  amount.value = +props.bill.outstanding.toFixed(2)
  waive.value = 0
}

function fillRound() {
  if (!props.bill) return
  const rem = props.bill.outstanding
  const floored = Math.floor(rem / 10) * 10
  amount.value = +floored.toFixed(2)
  waive.value = +(rem - floored).toFixed(2)
}

function fillHalf() {
  if (!props.bill) return
  amount.value = +(props.bill.outstanding / 2).toFixed(2)
  waive.value = 0
}

function onConfirm() {
  if (!props.bill) return
  emit('submit', {
    billId: props.bill.id,
    amount: Number(amount.value) || 0,
    waiveAmount: Number(waive.value) || 0,
    advanceNextPay: advance.value,
  })
}
</script>

<template>
  <ModalDialog
    :open="open"
    :title="bill ? `登记收款 · ${bill.room_no} 室 ${bill.tenant_display}` : '登记收款'"
    @close="emit('close')"
  >
    <template v-if="bill">
      <dl class="facts">
        <div class="fact">
          <dt>账单应收总额</dt>
          <dd>{{ formatMoney(bill.total_amount) }}</dd>
        </div>
        <div class="fact">
          <dt>当前还差（尚欠）</dt>
          <dd style="color: var(--red-600)">{{ formatMoney(bill.outstanding) }}</dd>
        </div>
      </dl>

      <div class="field">
        <label for="colAmount">本次实际收到多少钱？（元）</label>
        <input id="colAmount" v-model.number="amount" type="number" step="0.01" autofocus />
        <div class="quick-fills">
          <button type="button" class="btn" @click="fillFull">全额收齐</button>
          <button type="button" class="btn" @click="fillRound">抹掉零头</button>
          <button type="button" class="btn" @click="fillHalf">先收一半</button>
        </div>
      </div>

      <div class="field">
        <label for="colWaive">抹零优惠（元，不改房租水电明细）</label>
        <input id="colWaive" v-model.number="waive" type="number" step="0.01" />
      </div>

      <div class="note" :class="remainAfter === 0 ? 'note--green' : 'note--amber'">
        <AppIcon :name="remainAfter === 0 ? 'checkCircle' : 'info'" />
        <span v-if="remainAfter === 0">
          {{
            waive > 0
              ? `实收 ${formatMoney(amount)} + 抹零 ${formatMoney(waive)}，本次将全部结清！`
              : '本次收完即全部结清，将自动顺延下次交租日。'
          }}
        </span>
        <span v-else>
          属于分次 / 部分收款：本次记实收 {{ formatMoney(amount) }}，还欠 {{ formatMoney(remainAfter) }} 下次再补。
        </span>
      </div>

      <label class="check">
        <input v-model="advance" type="checkbox" />
        <span>收齐后，自动把下次交租日往后顺延一期</span>
      </label>
    </template>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">先不收了</button>
      <button type="button" class="btn btn-success btn-lg" @click="onConfirm">
        <AppIcon name="check" />确认已收到钱
      </button>
    </template>
  </ModalDialog>
</template>
