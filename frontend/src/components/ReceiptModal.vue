<script setup lang="ts">
import { computed } from 'vue'
import type { BillItem, ReceiptPrefs } from '../types/models'
import { amountToChineseUpper, formatMoney } from '../utils/format'
import AppIcon from './AppIcon.vue'
import ModalDialog from './ModalDialog.vue'
import ReceiptStamp from './ReceiptStamp.vue'

const props = defineProps<{
  open: boolean
  bill: BillItem | null
  receiptPrefs: ReceiptPrefs
}>()

const emit = defineEmits<{
  close: []
  printBill: [billId: number]
  copyWechat: [billId: number]
  openSignPad: []
}>()

const isPaid = computed(() => Boolean(props.bill && props.bill.outstanding === 0))

const readingRange = (prev?: number | null, curr?: number | null, usage?: number, unit = '') => {
  if (prev != null && curr != null) {
    return `${prev} → ${curr}（用 ${usage ?? 0} ${unit}）`
  }
  return `用量 ${usage ?? 0} ${unit}`
}

const displayDate = computed(() => {
  if (!props.bill) return ''
  return props.bill.paid_date || new Date().toISOString().slice(0, 10)
})
</script>

<template>
  <ModalDialog
    :open="open"
    :title="bill ? `房租与水电收款单 · ${bill.room_no} 室` : '房租与水电收款单'"
    @close="emit('close')"
  >
    <div v-if="bill" class="receipt receipt--modal">
      <div class="receipt-head">
        <div class="receipt-title">房租与水电收款单</div>
        <div class="receipt-sub">
          {{ bill.room_no }} 室 · 租客 {{ bill.tenant_display }} · {{ bill.bill_month }} · 单号 #{{ bill.id }}
        </div>
        <div class="receipt-status-bar">
          <span v-if="isPaid" class="pill pill-green">
            已收齐{{ bill.payment_method ? ` · ${bill.payment_method}` : '' }}
          </span>
          <span v-else-if="bill.paid_amount > 0" class="pill pill-amber">
            部分收款（已收 {{ formatMoney(bill.paid_amount) }}，尚欠 {{ formatMoney(bill.outstanding) }}）
          </span>
          <span v-else class="pill pill-red">待收款（尚欠 {{ formatMoney(bill.outstanding) }}）</span>
          <span class="receipt-date">日期：{{ displayDate }}</span>
        </div>
      </div>

      <div class="receipt-row">
        <span>
          房租
          <small v-if="bill.rent_start_date && bill.rent_end_date" class="receipt-detail">
            （{{ bill.rent_start_date }} 至 {{ bill.rent_end_date }}）
          </small>
        </span>
        <span class="val">{{ formatMoney(bill.rent_amount) }}</span>
      </div>

      <div class="receipt-row">
        <span>
          冷水费
          <small class="receipt-detail">{{ readingRange(bill.prev_water_reading, bill.current_water_reading, bill.water_usage, '吨') }}</small>
        </span>
        <span class="val">{{ formatMoney(bill.water_fee) }}</span>
      </div>

      <div class="receipt-row">
        <span>
          热水费
          <small class="receipt-detail">{{ readingRange(bill.prev_hot_water_reading, bill.current_hot_water_reading, bill.hot_water_usage, '吨') }}</small>
        </span>
        <span class="val">{{ formatMoney(bill.hot_water_fee) }}</span>
      </div>

      <div class="receipt-row">
        <span>
          电费
          <small class="receipt-detail">{{ readingRange(bill.prev_electric_reading, bill.current_electric_reading, bill.electric_usage, '度') }}</small>
        </span>
        <span class="val">{{ formatMoney(bill.electric_fee) }}</span>
      </div>

      <div v-if="bill.other_fee !== 0" class="receipt-row">
        <span>
          固定杂费 / 其他
          <small v-if="bill.extra_fee_note" class="receipt-detail">（{{ bill.extra_fee_note }}）</small>
        </span>
        <span class="val">{{ formatMoney(bill.other_fee) }}</span>
      </div>

      <div v-if="bill.waive_amount > 0" class="receipt-row">
        <span>抹零优惠</span>
        <span class="val" style="color: var(--green-600)">- {{ formatMoney(bill.waive_amount) }}</span>
      </div>

      <div class="receipt-total">
        <div>
          <div class="lbl">{{ isPaid ? '本次实收合计' : '本次应收合计' }}</div>
          <div class="receipt-upper">{{ amountToChineseUpper(isPaid ? bill.paid_amount : bill.total_amount) }}</div>
        </div>
        <span class="val">{{ formatMoney(isPaid ? bill.paid_amount : bill.total_amount) }}</span>
      </div>

      <div class="receipt-foot">
        <div class="sig-block">
          <div class="sig-label">收款人电子签名</div>
          <img
            v-if="receiptPrefs.signature_data_uri"
            class="sig-img"
            :src="receiptPrefs.signature_data_uri"
            alt="收款人电子签名"
          />
          <div v-else class="sig-fallback">{{ receiptPrefs.payee_name || '房东' }}</div>
          <div class="sig-meta">
            <span>收款人：{{ receiptPrefs.payee_name || '房东' }}</span>
            <span>{{ displayDate }}</span>
          </div>
        </div>
        <ReceiptStamp :stamp-src="receiptPrefs.stamp_data_uri" :payee-name="receiptPrefs.payee_name" />
      </div>
    </div>

    <template #footer>
      <button type="button" class="btn" @click="emit('openSignPad')">
        <AppIcon name="pen" />设置电子签名
      </button>
      <button v-if="bill" type="button" class="btn" @click="emit('copyWechat', bill.id)">
        <AppIcon name="message" />复制明细文案
      </button>
      <button v-if="bill" type="button" class="btn btn-primary btn-lg" @click="emit('printBill', bill.id)">
        <AppIcon name="fileText" />打印 / 另存 PDF
      </button>
    </template>
  </ModalDialog>
</template>
