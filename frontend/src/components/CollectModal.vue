<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { BillItem } from '../types/models'
import { formatMoney } from '../utils/format'
import AppIcon from './AppIcon.vue'
import ModalDialog from './ModalDialog.vue'

const props = defineProps<{
  simple?: boolean
  open: boolean
  bill: BillItem | null
  busy?: boolean
}>()

const emit = defineEmits<{
  close: []
  submit: [
    payload: {
      billId: number
      amount: number
      waiveAmount: number
      advanceNextPay: boolean
      paymentMethod: string
    },
  ]
}>()

const more = ref(false)
const amount = ref(0)
const waive = ref(0)
const advance = ref(true)
const paymentMethod = ref('微信')

watch(
  () => props.bill,
  (b) => {
    if (!b) return
    more.value = false
    amount.value = +b.outstanding.toFixed(2)
    waive.value = 0
    advance.value = true
    paymentMethod.value = '微信'
  },
  { immediate: true }
)

const isOverpay = computed(() => {
  if (!props.bill) return false
  const sum = +((Number(amount.value) || 0) + (Number(waive.value) || 0)).toFixed(2)
  return sum > +(props.bill.outstanding + 0.001).toFixed(2) || (Number(amount.value) || 0) < 0 || (Number(waive.value) || 0) < 0
})

const isEmptySubmit = computed(() => (Number(amount.value) || 0) <= 0 && (Number(waive.value) || 0) <= 0)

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
  if (!props.bill || props.busy || isOverpay.value || isEmptySubmit.value) return
  emit('submit', {
    billId: props.bill.id,
    amount: Number(amount.value) || 0,
    waiveAmount: Number(waive.value) || 0,
    advanceNextPay: advance.value,
    paymentMethod: paymentMethod.value,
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
      <p v-if="simple">{{ bill.bill_month }} 账单 · 还差 <strong>{{ formatMoney(bill.outstanding) }}</strong></p>
      <dl v-else class="facts">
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
        <label for="colAmount">实际收到（元）</label>
        <input id="colAmount" v-model.number="amount" type="number" step="0.01" autofocus />
        <div v-if="!simple || more" class="quick-fills">
          <button type="button" class="btn" @click="fillFull">全额收齐</button>
          <button type="button" class="btn" @click="fillRound">抹掉零头</button>
          <button type="button" class="btn" @click="fillHalf">先收一半</button>
        </div>
      </div>

      <button v-if="simple && !more" class="btn btn-soft" @click="more = true">其他情况（抹零、交租日）</button>
      <div class="form-grid">
        <div v-if="!simple || more" class="field">
          <label for="colWaive">抹零优惠（元，不改房租水电明细）</label>
          <input id="colWaive" v-model.number="waive" type="number" step="0.01" min="0" />
        </div>
        <div class="field">
          <label for="colMethod">收款方式</label>
          <select id="colMethod" v-model="paymentMethod">
            <option value="微信">微信</option>
            <option value="支付宝">支付宝</option>
            <option value="现金">现金</option>
            <option value="转账">银行转账</option>
          </select>
        </div>
      </div>

      <div v-if="isOverpay" class="note note--amber" style="color: var(--red-700)">
        <AppIcon name="alert" />
        <span>实收金额与抹零优惠合计不能超过当前尚欠 {{ formatMoney(bill.outstanding) }}。</span>
      </div>

      <div v-else class="note" :class="remainAfter === 0 ? 'note--green' : 'note--amber'">
        <AppIcon :name="remainAfter === 0 ? 'checkCircle' : 'info'" />
        <span v-if="remainAfter === 0">
          {{
            waive > 0
              ? `实收 ${formatMoney(amount)} + 抹零 ${formatMoney(waive)}，本次将全部结清！`
              : '本次收完，这张账单就结清了。'
          }}
        </span>
        <span v-else>
          这次收到 {{ formatMoney(amount) }}，还欠 {{ formatMoney(remainAfter) }} 下次再补。
        </span>
      </div>

      <label v-if="!simple || more" class="check">
        <input v-model="advance" type="checkbox" />
        <span>收齐后，按租期更新下次交租日（补收旧账不重复顺延）</span>
      </label>
    </template>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">先不收了</button>
      <button
        type="button"
        class="btn btn-success btn-lg"
        :disabled="busy || isOverpay || isEmptySubmit"
        @click="onConfirm"
      >
        <AppIcon name="check" />{{ busy ? '登记中…' : '确认已收到钱' }}
      </button>
    </template>
  </ModalDialog>
</template>
