<script setup lang="ts">
import { computed } from 'vue'
import type { BillItem, RoomItem } from '../types/models'
import { formatMoney } from '../utils/format'
import AppIcon from './AppIcon.vue'
import ModalDialog from './ModalDialog.vue'

const props = defineProps<{
  open: boolean
  room: RoomItem | null
  bills: BillItem[]
  historyCounts?: Record<string, number>
}>()

const emit = defineEmits<{
  close: []
  openCollect: [bill: BillItem]
  viewReceipt: [bill: BillItem]
  goBilling: [roomNo: string]
  openRenew: [room: RoomItem]
  openCheckout: [room: RoomItem]
  openMoveIn: [room: RoomItem]
  openEdit: [room: RoomItem]
  deleteRoom: [room: RoomItem]
}>()

const canDelete = computed(() => {
  const c = props.historyCounts
  return Boolean(c && (c.bills || 0) === 0 && (c.meters || 0) === 0)
})
</script>

<template>
  <ModalDialog
    :open="open"
    drawer
    :title="room ? `${room.room_no} 室 · ${room.status === '空置' ? '空置中' : room.tenant_name}` : '房间详情'"
    @close="emit('close')"
  >
    <template v-if="room">
      <dl class="facts">
        <div class="fact">
          <dt>当前租客</dt>
          <dd>{{ room.tenant_name || '暂无（空置）' }}</dd>
        </div>
        <div class="fact">
          <dt>联系电话</dt>
          <dd>{{ room.phone || '—' }}</dd>
        </div>
        <div class="fact">
          <dt>月租金 / 付款方式</dt>
          <dd>{{ formatMoney(room.monthly_rent) }}（{{ room.pay_cycle_label }}）</dd>
        </div>
        <div class="fact">
          <dt>押金</dt>
          <dd>{{ formatMoney(room.deposit) }}</dd>
        </div>
        <div class="fact">
          <dt>下次交租日</dt>
          <dd>{{ room.next_pay_date || '—' }}</dd>
        </div>
        <div class="fact">
          <dt>合同到期日</dt>
          <dd>{{ room.end_date || '—' }}</dd>
        </div>
      </dl>

      <dl class="facts">
        <div class="fact">
          <dt>上次冷水底数</dt>
          <dd>{{ room.cold_reading ?? '—' }} 吨</dd>
        </div>
        <div class="fact">
          <dt>上次热水底数</dt>
          <dd>{{ room.hot_reading ?? '—' }} 吨</dd>
        </div>
        <div class="fact">
          <dt>上次电表底数</dt>
          <dd>{{ room.elec_reading ?? '—' }} 度</dd>
        </div>
        <div class="fact">
          <dt>固定杂费</dt>
          <dd>{{ formatMoney(room.fixed_fee) }} / 月</dd>
        </div>
      </dl>

      <div v-if="room.status === '在租'" class="drawer-actions">
        <button
          v-if="bills.find((b) => b.outstanding > 0)"
          type="button"
          class="btn btn-success btn-lg"
          @click="emit('openCollect', bills.find((b) => b.outstanding > 0)!)"
        >
          <AppIcon name="banknote" />登记收款
        </button>
        <button type="button" class="btn btn-primary btn-lg" @click="emit('goBilling', room.room_no)">
          <AppIcon name="receipt" />去抄表出账
        </button>
        <button type="button" class="btn btn-soft btn-lg" @click="emit('openRenew', room)">
          <AppIcon name="pen" />一键续签
        </button>
        <button type="button" class="btn btn-danger-soft btn-lg" @click="emit('openCheckout', room)">
          <AppIcon name="logout" />办理退租结算
        </button>
      </div>

      <div v-else class="drawer-actions">
        <button type="button" class="btn btn-primary btn-lg" @click="emit('openMoveIn', room)">
          <AppIcon name="key" />登记新租客入住
        </button>
        <button v-if="canDelete" type="button" class="btn btn-danger-soft btn-lg" @click="emit('deleteRoom', room)">
          删除空房
        </button>
      </div>

      <div class="drawer-actions" style="margin-top: calc(var(--s-2) * -1)">
        <button type="button" class="btn" @click="emit('openEdit', room)">
          <AppIcon name="pen" />编辑房间信息 / 水电单价
        </button>
      </div>

      <div>
        <div class="panel-title" style="margin-bottom: var(--s-2)">这个房间的历史账单（换租客也不串历史）</div>
        <div v-if="!bills.length" class="task-meta">暂无历史账单</div>
        <div v-for="b in bills" v-else :key="b.id" class="bill-mini">
          <div>
            <div class="cell-strong">{{ b.bill_month }} 账单</div>
            <div class="task-meta">
              租客 {{ b.tenant_display }} · 应收 {{ formatMoney(b.total_amount) }} ·
              {{ b.outstanding > 0 ? `尚欠 ${formatMoney(b.outstanding)}` : '已收齐' }}
            </div>
          </div>
          <div class="cell-actions">
            <button type="button" class="btn btn-soft" @click="emit('viewReceipt', b)">收款单</button>
            <button v-if="b.outstanding > 0" type="button" class="btn btn-success" @click="emit('openCollect', b)">
              收款
            </button>
            <span v-else class="pill pill-green">已收齐</span>
          </div>
        </div>
      </div>
    </template>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">关闭</button>
    </template>
  </ModalDialog>
</template>
