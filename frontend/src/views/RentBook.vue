<script setup lang="ts">
import { computed, ref } from 'vue'
import type { BillItem, DashboardData, RoomItem } from '../types/models'
import { formatMoney } from '../utils/format'

const props = defineProps<{ dashboard: DashboardData; rooms: RoomItem[] }>()
const emit = defineEmits<{
  collect: [bill: BillItem]
  later: [bill: BillItem]
  receipt: [bill: BillItem]
  copy: [id: number]
  room: [room: RoomItem]
  bill: [roomNo: string]
  add: []
}>()
const search = ref('')
const matches = (room: string, tenant: string) => (room + ' ' + tenant).includes(search.value.trim())
const unpaid = computed(() => props.dashboard.unpaid_bills.filter(b => matches(b.room_no, b.tenant_display)))
const otherRooms = computed(() => {
  const occupied = new Set(unpaid.value.map(b => b.room_id))
  return props.rooms.filter(r => !occupied.has(r.id) && matches(r.room_no, r.tenant_name))
})
// 季付或跨月租期还没结束时，不催房东重复出账。
const prepaid = (r: RoomItem) => r.next_pay_date?.slice(0, 7) > props.dashboard.current_month
const shortDate = (s: string) => s ? s.replace(/^(\d{4})-0?(\d+)-0?(\d+)$/, '$1年$2月$3日') : ''
</script>

<template>
  <section class="book">
    <div class="summary">
      <div>本月收到 <strong>{{ formatMoney(dashboard.kpis.paid_this_month) }}</strong></div>
      <div>还没收齐（含往期） <strong>{{ formatMoney(dashboard.kpis.unpaid_amount) }}</strong></div>
    </div>
    <div v-if="!rooms.length && !unpaid.length" class="panel panel-body">
      <p>先记下第一间房，以后点房号就能看账。</p>
      <button class="btn btn-primary btn-lg" @click="emit('add')">添加第一间房</button>
    </div>
    <template v-else>
      <div class="heading">
        <h2>还没收齐 · {{ unpaid.length }} 笔</h2>
        <input v-model="search" type="search" aria-label="查找房号或租客" placeholder="查找房号或租客" />
      </div>
      <div class="panel">
        <p v-if="!unpaid.length" class="empty">{{ search ? '没找到符合条件的欠款。' : '目前没有待收的账单。' }}</p>
        <article v-for="b in unpaid" :key="b.id">
          <div class="identity">
            <button class="link" @click="emit('receipt', b)">{{ b.room_no }} 室 · {{ b.tenant_display }} ›</button>
            <div>{{ b.bill_month }} 账单<span v-if="b.paid_amount"> · 已收 {{ formatMoney(b.paid_amount) }}</span></div>
          </div>
          <div class="balance">
            <strong>{{ formatMoney(b.outstanding) }}</strong>
            <div :class="{ late: b.overdue_days > 0 }">{{ b.overdue_days ? '晚了 ' + b.overdue_days + ' 天' : b.due_in_days === 0 ? '今天收' : b.due_date ? shortDate(b.due_date) + ' 收' : '未约定日期' }}</div>
          </div>
          <div class="actions">
            <button class="btn btn-success btn-lg" @click="emit('collect', b)">收到钱了</button>
            <button class="btn" @click="emit('later', b)">晚点收</button>
            <button class="btn" @click="emit('copy', b.id)">复制微信账单</button>
          </div>
        </article>
      </div>
      <h2 v-if="otherRooms.length">其他房间</h2>
      <div v-if="otherRooms.length" class="panel">
        <article v-for="r in otherRooms" :key="r.id">
          <button class="link identity" @click="emit('room', r)">{{ r.room_no }} 室 · {{ r.tenant_name || '空房' }} ›</button>
          <span>{{ r.status === '空置' ? '空房' : r.billed_this_month ? '本月已结清' : prepaid(r) ? '下次 ' + shortDate(r.next_pay_date) + ' 收' : '本月还没算账' }}</span>
          <button v-if="r.status === '在租' && !r.billed_this_month && !prepaid(r)" class="btn btn-primary" @click="emit('bill', r.room_no)">算房租水电</button>
          <button v-else class="btn" @click="emit('room', r)">查看房间</button>
        </article>
      </div>
    </template>
  </section>
</template>

<style scoped>
.book { display:grid; gap:20px; min-width:0; }
.summary, .heading, article, .actions { display:flex; align-items:center; flex-wrap:wrap; gap:12px; }
.summary { padding:22px 26px; background:#124e47; color:white; border-radius:18px; }
.summary div { flex:1 1 240px; }
.summary strong { display:block; font-size:1.75em; margin-top:4px; font-variant-numeric:tabular-nums; }
.heading { justify-content:space-between; }
.heading input { width:min(100%, 16em); padding:10px 14px; border:1px solid #849e98; border-radius:10px; font:inherit; }
h2 { font-size:1.18em; margin:0; }
article { padding:18px 20px; gap:16px; }
article + article { border-top:1px solid #d5e2df; }
.identity { flex:1 1 155px; min-width:0; overflow-wrap:anywhere; }
.balance { flex:1 1 150px; }
.balance strong,.link { font-size:1.15em; font-weight:700; }
.link { background:none; border:0; padding:4px 0; cursor:pointer; color:#116456; text-align:left; }
.link:hover { text-decoration:underline; }
.identity div,.balance div,.empty { color:#475d59; margin-top:4px; }
.balance .late { color:#ac311f; font-weight:600; }
.actions .btn { min-height:48px; }
.empty { padding:18px 20px; }
</style>
