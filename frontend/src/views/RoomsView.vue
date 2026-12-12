<script setup lang="ts">
import { computed, ref } from 'vue'
import type { RoomItem } from '../types/models'
import { formatMoney } from '../utils/format'
import AppIcon from '../components/AppIcon.vue'
import EmptyState from '../components/EmptyState.vue'

const props = defineProps<{
  rooms: RoomItem[]
}>()

const emit = defineEmits<{
  openRoom: [room: RoomItem]
  openAddRoom: []
}>()

const filter = ref<'all' | 'overdue' | 'occupied' | 'vacant'>('all')
const viewMode = ref<'cards' | 'table'>('cards')
const keyword = ref('')

const overdueCount = computed(() => props.rooms.filter((r) => r.unpaid > 0).length)
const vacantCount = computed(() => props.rooms.filter((r) => r.status === '空置').length)

const filteredRooms = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  return props.rooms.filter((r) => {
    if (filter.value === 'overdue' && r.unpaid <= 0) return false
    if (filter.value === 'occupied' && (r.status !== '在租' || r.unpaid > 0)) return false
    if (filter.value === 'vacant' && r.status !== '空置') return false
    if (kw && !`${r.room_no} ${r.tenant_name} ${r.phone}`.toLowerCase().includes(kw)) return false
    return true
  })
})

function cardClass(r: RoomItem): string {
  if (r.status === '空置') return 'room--vacant'
  if (r.unpaid > 0) return 'room--overdue'
  if (!r.billed_this_month) return 'room--soon'
  return 'room--normal'
}
</script>

<template>
  <div>
    <div class="toolbar">
      <div class="chips">
        <button type="button" class="chip" :class="{ active: filter === 'all' }" @click="filter = 'all'">
          全部 <span class="chip-num">{{ rooms.length }}</span>
        </button>
        <button type="button" class="chip" :class="{ active: filter === 'overdue' }" @click="filter = 'overdue'">
          还没交钱 <span class="chip-num">{{ overdueCount }}</span>
        </button>
        <button type="button" class="chip" :class="{ active: filter === 'occupied' }" @click="filter = 'occupied'">
          正常在租
        </button>
        <button type="button" class="chip" :class="{ active: filter === 'vacant' }" @click="filter = 'vacant'">
          空置招租 <span class="chip-num">{{ vacantCount }}</span>
        </button>
        <div class="search">
          <AppIcon name="search" />
          <input v-model="keyword" placeholder="搜房号或姓名，如 302、张伟…" />
        </div>
      </div>

      <div class="chips">
        <button type="button" class="btn" @click="viewMode = viewMode === 'cards' ? 'table' : 'cards'">
          <AppIcon :name="viewMode === 'cards' ? 'table' : 'grid'" />
          {{ viewMode === 'cards' ? '切换为表格' : '切换为门牌卡片' }}
        </button>
        <button type="button" class="btn btn-primary" @click="emit('openAddRoom')">
          <AppIcon name="plus" />新增房间
        </button>
      </div>
    </div>

    <div v-if="viewMode === 'cards'" class="wall">
      <button
        v-for="r in filteredRooms"
        :key="r.id"
        type="button"
        class="room"
        :class="cardClass(r)"
        @click="emit('openRoom', r)"
      >
        <div class="room-head">
          <span class="room-no">{{ r.room_no }}<small>室</small></span>
          <span v-if="r.status === '空置'" class="pill pill-ink">空置招租</span>
          <span v-else-if="r.unpaid > 0" class="pill pill-red">尚欠房租</span>
          <span v-else-if="!r.billed_this_month" class="pill pill-amber">本月待出账</span>
          <span v-else class="pill pill-green">正常在租</span>
        </div>
        <div class="room-tenant">
          {{ r.status === '空置' ? '暂无租客' : `${r.tenant_name} · ${r.pay_cycle_label}` }}
        </div>
        <div class="room-sub">
          月租金 {{ formatMoney(r.monthly_rent) }}{{ r.phone ? ` · ${r.phone}` : '' }}
        </div>
        <div class="room-foot">
          <span v-if="r.status === '空置'">点我登记新租客入住</span>
          <span v-else-if="r.unpaid > 0" style="color: var(--red-600)">尚欠 {{ formatMoney(r.unpaid) }}</span>
          <span v-else-if="!r.billed_this_month" style="color: var(--amber-600)">每月 {{ r.pay_day }} 日交租</span>
          <span v-else>下次交租 {{ r.next_pay_date || '—' }}</span>
          <span class="go">点开办理 <AppIcon name="arrowRight" /></span>
        </div>
      </button>

      <div v-if="!filteredRooms.length" style="grid-column: 1 / -1">
        <EmptyState kind="noResult" title="没有找到匹配的房间" sub="换个房号或姓名再试试" />
      </div>
    </div>

    <div v-else class="panel table-wrap">
      <EmptyState
        v-if="!filteredRooms.length"
        kind="noResult"
        title="没有找到匹配的房间"
        sub="换个房号或姓名再试试"
      />
      <table v-else>
        <thead>
          <tr>
            <th>房号</th>
            <th>状态</th>
            <th>租客</th>
            <th class="num">月租 / 周期</th>
            <th>下次交租</th>
            <th>合同到期</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in filteredRooms" :key="r.id">
            <td class="cell-strong">{{ r.room_no }} 室</td>
            <td>
              <span v-if="r.status === '空置'" class="pill pill-ink">空置</span>
              <span v-else-if="r.unpaid > 0" class="pill pill-red">欠 {{ formatMoney(r.unpaid) }}</span>
              <span v-else class="pill pill-green">正常</span>
            </td>
            <td>{{ r.tenant_name || '—' }}</td>
            <td class="num">{{ formatMoney(r.monthly_rent) }} / {{ r.pay_cycle_label }}</td>
            <td>{{ r.next_pay_date || '—' }}</td>
            <td>{{ r.end_date || '—' }}</td>
            <td>
              <button type="button" class="btn btn-soft" @click="emit('openRoom', r)">查看 / 办理</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>
