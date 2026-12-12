<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import type { BillItem, ReceiptPrefs, RoomItem } from '../types/models'
import { amountToChineseUpper, computeBillPreview, formatMoney, localCurrentMonth } from '../utils/format'
import AppIcon from '../components/AppIcon.vue'
import EmptyState from '../components/EmptyState.vue'
import ModalDialog from '../components/ModalDialog.vue'
import ReceiptStamp from '../components/ReceiptStamp.vue'

const props = defineProps<{
  simple?: boolean
  occupiedRooms: RoomItem[]
  recentBills: BillItem[]
  receiptPrefs: ReceiptPrefs
  initialRoomNo?: string
  currentMonth: string
  batchBusy?: boolean
}>()

const emit = defineEmits<{
  createBill: [payload: Record<string, unknown>, copyWechat: boolean]
  batchBilling: [month: string]
  monthChange: [month: string]
  openCollect: [bill: BillItem]
  viewReceipt: [bill: BillItem]
  openSignPad: []
  undoPayment: [billId: number]
  deleteBill: [bill: BillItem]
  editBill: [billId: number, payload: Record<string, unknown>]
  printBill: [billId: number]
  copyWechat: [billId: number]
  exportExcel: [month: string]
}>()

import RentPeriod from '../components/RentPeriod.vue'
import type { RentQuote } from '../api/bridge'

const custom = ref(false)
const quote = ref<RentQuote | null>(null)
const selectedRoomNo = ref('')
const billMonth = ref(props.currentMonth || localCurrentMonth())
const dueDate = ref('')
const coldReading = ref<number>(0)
const hotReading = ref<number>(0)
const elecReading = ref<number>(0)
const extraFee = ref<number>(0)
const coldSwapped = ref(false)
const oldColdFinal = ref<number>(0)
const newColdStart = ref<number>(0)
const hotSwapped = ref(false)
const oldHotFinal = ref<number>(0)
const newHotStart = ref<number>(0)
const elecSwapped = ref(false)
const oldElecFinal = ref<number>(0)
const newElecStart = ref<number>(0)

// P2-7：补录水电 / 编辑未收账单弹窗状态
const editingBill = ref<BillItem | null>(null)
const editBillForm = reactive({
  water_usage: 0,
  water_fee: 0,
  hot_water_usage: 0,
  hot_water_fee: 0,
  electric_usage: 0,
  electric_fee: 0,
  other_fee: 0,
  extra_fee_note: '',
})

function openEditBill(b: BillItem) {
  editingBill.value = b
  editBillForm.water_usage = Number(b.water_usage || 0)
  editBillForm.water_fee = Number(b.water_fee || 0)
  editBillForm.hot_water_usage = Number(b.hot_water_usage || 0)
  editBillForm.hot_water_fee = Number(b.hot_water_fee || 0)
  editBillForm.electric_usage = Number(b.electric_usage || 0)
  editBillForm.electric_fee = Number(b.electric_fee || 0)
  editBillForm.other_fee = Number(b.other_fee || 0)
  editBillForm.extra_fee_note = b.extra_fee_note || ''
}

function submitEditBill() {
  if (!editingBill.value) return
  emit('editBill', editingBill.value.id, {
    water_usage: Number(editBillForm.water_usage) || 0,
    water_fee: Number(editBillForm.water_fee) || 0,
    hot_water_usage: Number(editBillForm.hot_water_usage) || 0,
    hot_water_fee: Number(editBillForm.hot_water_fee) || 0,
    electric_usage: Number(editBillForm.electric_usage) || 0,
    electric_fee: Number(editBillForm.electric_fee) || 0,
    other_fee: Number(editBillForm.other_fee) || 0,
    extra_fee_note: editBillForm.extra_fee_note.trim(),
  })
  editingBill.value = null
}

const currentRoom = computed(
  () => props.occupiedRooms.find((r) => r.room_no === selectedRoomNo.value) ?? props.occupiedRooms[0] ?? null
)

const needBatchCount = computed(
  () => props.occupiedRooms.filter((r) => !r.billed_this_month).length
)

function syncRoomDefaults(r: RoomItem | null) {
  if (!r) return
  custom.value = false
  selectedRoomNo.value = r.room_no
  coldReading.value = r.cold_reading ?? 0
  hotReading.value = r.hot_reading ?? 0
  elecReading.value = r.elec_reading ?? 0
  extraFee.value = 0
  dueDate.value = r.next_pay_date || `${billMonth.value}-01`
  coldSwapped.value = false
  oldColdFinal.value = r.cold_reading ?? 0
  newColdStart.value = 0
  hotSwapped.value = false
  oldHotFinal.value = r.hot_reading ?? 0
  newHotStart.value = 0
  elecSwapped.value = false
  oldElecFinal.value = r.elec_reading ?? 0
  newElecStart.value = 0
}

watch(
  () => props.initialRoomNo,
  (roomNo) => {
    if (roomNo) {
      const target = props.occupiedRooms.find((r) => r.room_no === roomNo)
      if (target) syncRoomDefaults(target)
    }
  },
  { immediate: true }
)

watch(
  () => props.occupiedRooms,
  (list) => {
    if (!list.length) return
    if (!selectedRoomNo.value || !list.some((r) => r.room_no === selectedRoomNo.value)) {
      const target =
        (props.initialRoomNo && list.find((r) => r.room_no === props.initialRoomNo)) ||
        list.find((r) => !r.billed_this_month) ||
        list[0]
      syncRoomDefaults(target)
    }
  },
  { immediate: true }
)

watch(
  () => props.currentMonth,
  (m) => {
    if (m && m !== billMonth.value) {
      billMonth.value = m
    }
  }
)

watch(billMonth, (m) => {
  custom.value = false
  if (m && /^\d{4}-\d{2}$/.test(m) && m !== props.currentMonth) {
    emit('monthChange', m)
  }
})

const meterRegressionMsg = computed(() => {
  const r = currentRoom.value
  if (!r) return ''
  const errs: string[] = []
  if (!coldSwapped.value && r.cold_reading !== null && (Number(coldReading.value) || 0) < r.cold_reading) {
    errs.push(`冷水表本次读数（${coldReading.value}）小于上期底数（${r.cold_reading}），若换过冷水表请勾选下方换表选项`)
  }
  if (!hotSwapped.value && r.hot_reading !== null && (Number(hotReading.value) || 0) < r.hot_reading) {
    errs.push(`热水表本次读数（${hotReading.value}）小于上期底数（${r.hot_reading}），若换过热水表请勾选下方换表选项`)
  }
  if (!elecSwapped.value && r.elec_reading !== null && (Number(elecReading.value) || 0) < r.elec_reading) {
    errs.push(`电表本次读数（${elecReading.value}）小于上期底数（${r.elec_reading}），若换过电表请勾选下方换表选项`)
  }
  return errs.join('；')
})

function onRoomSelectChange() {
  syncRoomDefaults(currentRoom.value)
}

const preview = computed(() => {
  const r = currentRoom.value
  if (!r) {
    return { coldUse: 0, hotUse: 0, elecUse: 0, coldFee: 0, hotFee: 0, elecFee: 0, total: 0 }
  }
  const rent = rentTotal.value
  // 固定杂费按「每张账单收一次」，与批量出账、退租结算、旧 Tk 端保持一致，不乘付款周期。
  const fixed = +Number(r.fixed_fee || 0).toFixed(2)
  return computeBillPreview({
    rent,
    fixed,
    prevCold: r.cold_reading ?? 0,
    currCold: Number(coldReading.value) || 0,
    coldRate: r.water_price || 0,
    prevHot: r.hot_reading ?? 0,
    currHot: Number(hotReading.value) || 0,
    hotRate: r.hot_water_price || 0,
    prevElec: r.elec_reading ?? 0,
    currElec: Number(elecReading.value) || 0,
    elecRate: r.electric_price || 0,
    extra: Number(extraFee.value) || 0,
    coldSwapped: coldSwapped.value,
    oldColdFinal: Number(oldColdFinal.value) || 0,
    newColdStart: Number(newColdStart.value) || 0,
    hotSwapped: hotSwapped.value,
    oldHotFinal: Number(oldHotFinal.value) || 0,
    newHotStart: Number(newHotStart.value) || 0,
    elecSwapped: elecSwapped.value,
    oldElecFinal: Number(oldElecFinal.value) || 0,
    newElecStart: Number(newElecStart.value) || 0,
  })
})

const rentTotal = computed(() => {
  const r = currentRoom.value
  if (!r) return 0
  if (custom.value) return quote.value?.rent_amount ?? 0
  return +(r.monthly_rent * (r.pay_cycle_months || 1)).toFixed(2)
})

const fixedTotal = computed(() => {
  const r = currentRoom.value
  if (!r) return 0
  return +Number(r.fixed_fee || 0).toFixed(2)
})

function submitBill(copyWechat: boolean) {
  const r = currentRoom.value
  if (!r) return
  if (custom.value && !quote.value) return
  const p = preview.value
  const meterReplacement: Record<string, unknown> = {}
  if (coldSwapped.value) {
    meterReplacement.water_replaced = true
    meterReplacement.water_old_final = Number(oldColdFinal.value) || (r.cold_reading ?? 0)
    meterReplacement.water_new_start = Number(newColdStart.value) || 0
  }
  if (hotSwapped.value) {
    meterReplacement.hot_water_replaced = true
    meterReplacement.hot_water_old_final = Number(oldHotFinal.value) || (r.hot_reading ?? 0)
    meterReplacement.hot_water_new_start = Number(newHotStart.value) || 0
  }
  if (elecSwapped.value) {
    meterReplacement.electric_replaced = true
    meterReplacement.electric_old_final = Number(oldElecFinal.value) || (r.elec_reading ?? 0)
    meterReplacement.electric_new_start = Number(newElecStart.value) || 0
  }
  const replacementPayload = Object.keys(meterReplacement).length ? meterReplacement : null
  emit(
    'createBill',
    {
      room_id: r.id,
      bill_month: billMonth.value,
      rent_amount: rentTotal.value,
      ...(custom.value && quote.value ? {
        custom_period: true, rent_start_date: quote.value.start, rent_end_date: quote.value.end,
      } : {}),
      water_usage: p.coldUse,
      water_fee: p.coldFee,
      hot_water_usage: p.hotUse,
      hot_water_fee: p.hotFee,
      electric_usage: p.elecUse,
      electric_fee: p.elecFee,
      other_fee: +(fixedTotal.value + (Number(extraFee.value) || 0)).toFixed(2),
      total_amount: p.total,
      due_date: dueDate.value,
      prev_water_reading: r.cold_reading ?? 0,
      prev_hot_water_reading: r.hot_reading ?? 0,
      prev_electric_reading: r.elec_reading ?? 0,
      current_water_reading: Number(coldReading.value) || 0,
      current_hot_water_reading: Number(hotReading.value) || 0,
      current_electric_reading: Number(elecReading.value) || 0,
      save_meter_reading: true,
      meter_replacement: replacementPayload,
    },
    copyWechat
  )
}
</script>

<template>
  <div>
    <div v-if="!simple" class="banner">
      <div>
        <div class="banner-title"><AppIcon name="zap" />懒人快捷：本月一键批量出账</div>
        <div class="banner-sub">
          自动跳过本月已出账的房间，先把固定房租账单批量建好，水电表可以后面再补录。
        </div>
      </div>
      <button
        type="button"
        class="btn btn-primary btn-lg"
        :disabled="batchBusy || needBatchCount === 0"
        @click="emit('batchBilling', billMonth)"
      >
        {{ batchBusy ? '正在批量出账…' : `一键批量出账（${needBatchCount} 户待出）` }}
      </button>
    </div>

    <div v-if="!occupiedRooms.length" class="panel">
      <div class="panel-body">
        <EmptyState kind="noTodo" title="暂无在租房间" sub="请先在「全部房间」新增房间并登记租客入住" />
      </div>
    </div>

    <div v-else class="grid-2">
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title"><AppIcon name="pen" />{{ simple ? '选房间' : '第一步：选房间、填读数' }}</div>
          <select v-model="selectedRoomNo" class="select-inline" @change="onRoomSelectChange">
            <option v-for="r in occupiedRooms" :key="r.id" :value="r.room_no">
              {{ r.room_no }} 室 · {{ r.tenant_name }}（{{ r.pay_cycle_label }}）{{ r.billed_this_month ? ' · 已出账' : '' }}
            </option>
          </select>
        </div>
        <div v-if="currentRoom" class="panel-body">
          <div class="form-grid">
            <div v-if="!simple || currentRoom.water_price > 0" class="field">
              <label for="inCold">本次冷水表读数（吨）</label>
              <input id="inCold" v-model.number="coldReading" type="number" step="0.1" />
              <div class="field-hint">
                <span>上期 {{ currentRoom.cold_reading ?? 0 }} → 本次用 {{ preview.coldUse }} 吨</span>
                <span>{{ formatMoney(preview.coldFee) }}</span>
              </div>
            </div>

            <div v-if="!simple || currentRoom.hot_water_price > 0" class="field">
              <label for="inHot">本次热水表读数（吨）</label>
              <input id="inHot" v-model.number="hotReading" type="number" step="0.1" />
              <div class="field-hint">
                <span>上期 {{ currentRoom.hot_reading ?? 0 }} → 本次用 {{ preview.hotUse }} 吨</span>
                <span>{{ formatMoney(preview.hotFee) }}</span>
              </div>
            </div>

            <div v-if="!simple || currentRoom.electric_price > 0" class="field">
              <label for="inElec">本次电表读数（度）</label>
              <input id="inElec" v-model.number="elecReading" type="number" step="0.1" />
              <div class="field-hint">
                <span v-if="elecSwapped">换表合并用量 {{ preview.elecUse }} 度</span>
                <span v-else>上期 {{ currentRoom.elec_reading ?? 0 }} → 本次用 {{ preview.elecUse }} 度</span>
                <span>{{ formatMoney(preview.elecFee) }}</span>
              </div>
            </div>

            <div class="field">
              <label for="inExtra">临时费用 / 扣减（元，可选）</label>
              <input id="inExtra" v-model.number="extraFee" type="number" step="0.01" />
              <div class="field-hint field-hint--muted">如换灯泡、维修费，没有就填 0</div>
            </div>

            <div class="field">
              <label for="inMonth">账单月份</label>
              <input id="inMonth" v-model="billMonth" type="month" />
            </div>

            <div class="field">
              <label for="inDue">哪天收钱</label>
              <input id="inDue" v-model="dueDate" :type="simple ? 'date' : 'text'" placeholder="YYYY-MM-DD" />
            </div>

            <div class="field field--full sub-box">
              <label class="check"><input v-model="custom" type="checkbox" />自定义本单租期</label>
              <RentPeriod v-if="custom" v-model="quote" :room-id="currentRoom.id" :month="billMonth" />
            </div>
            <details v-if="!simple || currentRoom.water_price || currentRoom.hot_water_price || currentRoom.electric_price" class="field field--full" :open="!simple">
              <summary style="cursor:pointer">换过水表或电表？</summary>
            <div class="field field--full sub-box">
              <label class="check">
                <input v-model="coldSwapped" type="checkbox" />
                <span>这个月中途换过冷水表？（勾选后按「旧表终值 + 新表读数」合并算账）</span>
              </label>
              <div v-if="coldSwapped" class="form-grid" style="margin-top: var(--s-3); margin-bottom: var(--s-3)">
                <div class="field">
                  <label for="inOldColdFinal">旧冷水表最终读数</label>
                  <input id="inOldColdFinal" v-model.number="oldColdFinal" type="number" step="0.1" />
                </div>
                <div class="field">
                  <label for="inNewColdStart">新冷水表初始底数</label>
                  <input id="inNewColdStart" v-model.number="newColdStart" type="number" step="0.1" />
                </div>
              </div>

              <label class="check" style="margin-top: var(--s-2)">
                <input v-model="hotSwapped" type="checkbox" />
                <span>这个月中途换过热水表？（勾选后按「旧表终值 + 新表读数」合并算账）</span>
              </label>
              <div v-if="hotSwapped" class="form-grid" style="margin-top: var(--s-3); margin-bottom: var(--s-3)">
                <div class="field">
                  <label for="inOldHotFinal">旧热水表最终读数</label>
                  <input id="inOldHotFinal" v-model.number="oldHotFinal" type="number" step="0.1" />
                </div>
                <div class="field">
                  <label for="inNewHotStart">新热水表初始底数</label>
                  <input id="inNewHotStart" v-model.number="newHotStart" type="number" step="0.1" />
                </div>
              </div>

              <label class="check" style="margin-top: var(--s-2)">
                <input v-model="elecSwapped" type="checkbox" />
                <span>这个月中途换过电表？（勾选后自动按「旧表终值 + 新表读数」合并算账）</span>
              </label>
              <div v-if="elecSwapped" class="form-grid" style="margin-top: var(--s-3)">
                <div class="field">
                  <label for="inOldElecFinal">旧电表拆下时的最终读数</label>
                  <input id="inOldElecFinal" v-model.number="oldElecFinal" type="number" step="0.1" />
                </div>
                <div class="field">
                  <label for="inNewElecStart">新电表装上时的初始底数</label>
                  <input id="inNewElecStart" v-model.number="newElecStart" type="number" step="0.1" />
                </div>
              </div>
            </div>
            </details>
          </div>
        </div>
      </div>

      <div v-if="currentRoom">
        <div class="receipt">
          <div class="receipt-head">
            <div class="receipt-title">房租与水电收款单</div>
            <div class="receipt-sub">{{ currentRoom.room_no }} 室 · 租客 {{ currentRoom.tenant_name }} · {{ billMonth }}</div>
          </div>

          <div class="receipt-row">
            <span>房租（{{ custom ? '自定义' : currentRoom.pay_cycle_label }}）
              <small v-if="custom && quote" class="receipt-detail">{{ quote.start }} 至 {{ quote.end }}</small></span>
            <span class="val">{{ formatMoney(rentTotal) }}</span>
          </div>
          <div v-if="!simple || fixedTotal" class="receipt-row">
            <span>
              固定杂费
              <small class="receipt-detail">（{{ currentRoom.fixed_fee_note || '物业 / 网络等' }}）</small>
            </span>
            <span class="val">{{ formatMoney(fixedTotal) }}</span>
          </div>
          <div v-if="!simple || currentRoom.water_price" class="receipt-row">
            <span>
              冷水费
              <small class="receipt-detail">
                {{ currentRoom.cold_reading ?? 0 }} → {{ coldReading }}（用 {{ preview.coldUse }} 吨 × {{ currentRoom.water_price }}）
              </small>
            </span>
            <span class="val">{{ formatMoney(preview.coldFee) }}</span>
          </div>
          <div v-if="!simple || currentRoom.hot_water_price" class="receipt-row">
            <span>
              热水费
              <small class="receipt-detail">
                {{ currentRoom.hot_reading ?? 0 }} → {{ hotReading }}（用 {{ preview.hotUse }} 吨 × {{ currentRoom.hot_water_price }}）
              </small>
            </span>
            <span class="val">{{ formatMoney(preview.hotFee) }}</span>
          </div>
          <div v-if="!simple || currentRoom.electric_price" class="receipt-row">
            <span>
              电费
              <small class="receipt-detail">
                <template v-if="elecSwapped">换表合并用 {{ preview.elecUse }} 度 × {{ currentRoom.electric_price }}</template>
                <template v-else>{{ currentRoom.elec_reading ?? 0 }} → {{ elecReading }}（用 {{ preview.elecUse }} 度 × {{ currentRoom.electric_price }}）</template>
              </small>
            </span>
            <span class="val">{{ formatMoney(preview.elecFee) }}</span>
          </div>
          <div v-if="extraFee !== 0" class="receipt-row">
            <span>临时费用 / 扣减</span>
            <span class="val">{{ formatMoney(extraFee) }}</span>
          </div>

          <div class="receipt-total">
            <div>
              <div class="lbl">本次合计金额</div>
              <div class="receipt-upper">{{ amountToChineseUpper(preview.total) }}</div>
            </div>
            <span class="val">{{ formatMoney(preview.total) }}</span>
          </div>

          <div v-if="!simple" class="receipt-foot">
            <button
              type="button"
              class="sig-block sig-block--btn"
              title="点击手写或修改电子签名"
              @click="emit('openSignPad')"
            >
              <div class="sig-label">收款人电子签名（点击可重签）</div>
              <img
                v-if="receiptPrefs.signature_data_uri"
                class="sig-img"
                :src="receiptPrefs.signature_data_uri"
                alt="收款人电子签名"
              />
              <div v-else class="sig-fallback">{{ receiptPrefs.payee_name || '房东' }}</div>
              <div class="sig-meta">
                <span>收款人：{{ receiptPrefs.payee_name || '房东' }}</span>
                <span>{{ dueDate || billMonth }}</span>
              </div>
            </button>
            <ReceiptStamp :stamp-src="receiptPrefs.stamp_data_uri" :payee-name="receiptPrefs.payee_name" />
          </div>
        </div>

        <div v-if="meterRegressionMsg" class="note note--amber" style="margin-top: var(--s-3); color: var(--red-700)">
          <AppIcon name="alert" />
          <span>{{ meterRegressionMsg }}</span>
        </div>

        <div class="receipt-actions" :style="simple ? { flexDirection: 'column-reverse', display: 'flex' } : {}">
          <button
            type="button"
            class="btn btn-block" :class="{ 'btn-primary btn-lg': !simple }"
            :disabled="Boolean(meterRegressionMsg) || (custom && !quote)"
            @click="submitBill(true)"
          >
            <AppIcon name="check" />{{ simple ? '保存并复制微信账单' : '确认生成账单并复制微信通知' }}
          </button>
          <button
            type="button"
            class="btn btn-block" :class="{ 'btn-primary btn-lg': simple }"
            :disabled="Boolean(meterRegressionMsg) || (custom && !quote)"
            @click="submitBill(false)"
          >
            {{ simple ? '保存，回收租本' : '仅保存账单' }}
          </button>
        </div>
        <div v-if="!simple" class="receipt-note">生成后可在下方「最近账单记录」里补录或撤回收款</div>
      </div>
    </div>

    <div class="panel" style="margin-top: var(--s-5)">
      <div class="panel-head">
        <div class="panel-title"><AppIcon name="fileText" />最近账单记录</div>
        <button type="button" class="btn" @click="emit('exportExcel', billMonth)">
          <AppIcon name="download" />导出 Excel (CSV)
        </button>
      </div>
      <div class="table-wrap">
        <EmptyState
          v-if="!recentBills.length"
          kind="noTodo"
          title="还没有账单记录"
          sub="在上方选好房间填读数即可生成第一笔账单"
        />
        <table v-else>
          <thead>
            <tr>
              <th>月份</th>
              <th>房间</th>
              <th>租客快照</th>
              <th class="num">应收合计</th>
              <th class="num">尚欠金额</th>
              <th>状态</th>
              <th>常用操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="b in recentBills" :key="b.id">
              <td>{{ b.bill_month }}</td>
              <td class="cell-strong">{{ b.room_no }} 室</td>
              <td>{{ b.tenant_display }}</td>
              <td class="num cell-strong">{{ formatMoney(b.total_amount) }}</td>
              <td
                class="num"
                :style="{ color: b.outstanding > 0 ? 'var(--red-600)' : 'var(--green-600)', fontWeight: 700 }"
              >
                {{ formatMoney(b.outstanding) }}
              </td>
              <td>
                <span v-if="b.outstanding === 0" class="pill pill-green">已收齐</span>
                <span v-else-if="b.paid_amount > 0" class="pill pill-amber">部分收款</span>
                <span v-else class="pill pill-red">未收</span>
              </td>
              <td>
                <div class="cell-actions">
                  <button v-if="b.outstanding > 0" type="button" class="btn btn-success" @click="emit('openCollect', b)">
                    登记收款
                  </button>
                  <button v-else type="button" class="btn" @click="emit('undoPayment', b.id)">
                    撤销收款
                  </button>
                  <button type="button" class="btn btn-soft" @click="emit('viewReceipt', b)">收款单</button>
                  <button type="button" class="btn" @click="emit('copyWechat', b.id)">复制明细</button>
                  <button type="button" class="btn" @click="emit('printBill', b.id)">打印</button>
                  <button
                    v-if="b.paid_amount === 0 && b.waive_amount === 0"
                    type="button"
                    class="btn"
                    @click="openEditBill(b)"
                  >
                    补录水电
                  </button>
                  <button
                    v-if="b.paid_amount === 0 && b.waive_amount === 0"
                    type="button"
                    class="btn btn-danger-soft"
                    @click="emit('deleteBill', b)"
                  >
                    删除
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <ModalDialog
      :open="Boolean(editingBill)"
      :title="editingBill ? `补录水电 · ${editingBill.room_no} 室 ${editingBill.bill_month}` : '补录水电'"
      @close="editingBill = null"
    >
      <div v-if="editingBill" class="form-grid">
        <div class="field">
          <label for="ebColdUse">冷水用量（吨）</label>
          <input id="ebColdUse" v-model.number="editBillForm.water_usage" type="number" step="0.1" />
        </div>
        <div class="field">
          <label for="ebColdFee">冷水费（元）</label>
          <input id="ebColdFee" v-model.number="editBillForm.water_fee" type="number" step="0.01" />
        </div>
        <div class="field">
          <label for="ebHotUse">热水用量（吨）</label>
          <input id="ebHotUse" v-model.number="editBillForm.hot_water_usage" type="number" step="0.1" />
        </div>
        <div class="field">
          <label for="ebHotFee">热水费（元）</label>
          <input id="ebHotFee" v-model.number="editBillForm.hot_water_fee" type="number" step="0.01" />
        </div>
        <div class="field">
          <label for="ebElecUse">用电量（度）</label>
          <input id="ebElecUse" v-model.number="editBillForm.electric_usage" type="number" step="0.1" />
        </div>
        <div class="field">
          <label for="ebElecFee">电费（元）</label>
          <input id="ebElecFee" v-model.number="editBillForm.electric_fee" type="number" step="0.01" />
        </div>
        <div class="field">
          <label for="ebOtherFee">固定杂费 / 临时费用（元）</label>
          <input id="ebOtherFee" v-model.number="editBillForm.other_fee" type="number" step="0.01" />
        </div>
        <div class="field">
          <label for="ebNote">费用备注（可选）</label>
          <input id="ebNote" v-model="editBillForm.extra_fee_note" type="text" placeholder="如物业、补录水电" />
        </div>
      </div>
      <template #footer>
        <button type="button" class="btn" @click="editingBill = null">取消</button>
        <button type="button" class="btn btn-primary" @click="submitEditBill">保存补录</button>
      </template>
    </ModalDialog>
  </div>
</template>
