<script setup lang="ts">
import type { BillItem, DashboardData, RoomItem } from '../types/models'
import { formatMoney } from '../utils/format'
import AppIcon from '../components/AppIcon.vue'
import EmptyState from '../components/EmptyState.vue'
import MoneyText from '../components/MoneyText.vue'

defineProps<{
  dashboard: DashboardData
}>()

const emit = defineEmits<{
  switchPage: [page: 'home' | 'rooms' | 'billing' | 'ledger']
  openCollect: [bill: BillItem]
  copyWechat: [billId: number]
  goBilling: [roomNo: string]
  openRenew: [room: RoomItem]
}>()

function scrollToCollect() {
  document.getElementById('collectPanel')?.scrollIntoView({ behavior: 'smooth' })
}
</script>

<template>
  <div>
    <div class="kpi-grid">
      <article class="kpi kpi--paid" role="button" tabindex="0" @click="emit('switchPage', 'ledger')">
        <div class="kpi-top">
          <span class="kpi-label">本月已收房租</span>
          <span class="kpi-icon"><AppIcon name="banknote" /></span>
        </div>
        <div class="kpi-value"><MoneyText :value="dashboard.kpis.paid_this_month" /></div>
        <div class="kpi-bar"><i :style="{ width: dashboard.kpis.collection_rate + '%' }" /></div>
        <div class="kpi-foot">
          <span class="pill pill-green">已收 {{ dashboard.kpis.collection_rate }}%</span>
          <span>点我看收支明细</span>
        </div>
      </article>

      <article class="kpi kpi--unpaid" role="button" tabindex="0" @click="scrollToCollect">
        <div class="kpi-top">
          <span class="kpi-label">本月还没收齐</span>
          <span class="kpi-icon"><AppIcon name="clock" /></span>
        </div>
        <div class="kpi-value"><MoneyText :value="dashboard.kpis.unpaid_amount" /></div>
        <div class="kpi-foot">
          <span class="pill" :class="dashboard.kpis.unpaid_count ? 'pill-red' : 'pill-green'">
            {{ dashboard.kpis.unpaid_count ? `${dashboard.kpis.unpaid_count} 户待收` : '全部收齐' }}
          </span>
          <span>在下方点「登记收款」即可销账</span>
        </div>
      </article>

      <article class="kpi kpi--rooms" role="button" tabindex="0" @click="emit('switchPage', 'rooms')">
        <div class="kpi-top">
          <span class="kpi-label">全部房间概况</span>
          <span class="kpi-icon"><AppIcon name="building" /></span>
        </div>
        <div class="kpi-value">
          {{ dashboard.kpis.occupied_count }}<small>在租</small> / {{ dashboard.kpis.vacant_count }}<small>空置</small>
        </div>
        <div class="kpi-foot">
          <span class="pill pill-teal">共 {{ dashboard.kpis.total_rooms }} 户</span>
          <span>点门牌号可收款、续签、退租</span>
        </div>
      </article>
    </div>

    <div class="grid-2">
      <div id="collectPanel" class="panel">
        <div class="panel-head">
          <div class="panel-title">
            <AppIcon name="banknote" />
            <span>该收钱了</span>
            <span class="pill" :class="dashboard.unpaid_bills.length ? 'pill-red' : 'pill-green'">
              {{ dashboard.unpaid_bills.length }} 笔
            </span>
          </div>
          <span class="panel-hint">支持分次收款 · 抹零 · 随时撤回</span>
        </div>
        <div class="panel-body">
          <EmptyState
            v-if="!dashboard.unpaid_bills.length"
            kind="allPaid"
            title="账单已全部收齐"
            sub="本月款项已结清，省心又省力"
          />
          <div
            v-for="b in dashboard.unpaid_bills"
            v-else
            :key="b.id"
            class="task"
            :class="b.overdue_days > 0 ? 'task--urgent' : 'task--soon'"
          >
            <div class="task-main">
              <div class="door">{{ b.room_no }}</div>
              <div>
                <div class="task-title">
                  <span>{{ b.tenant_display }}</span>
                  <span v-if="b.overdue_days > 0" class="pill pill-red">晚交 {{ b.overdue_days }} 天</span>
                  <span v-else class="pill pill-amber">{{ b.due_in_days ?? 0 }} 天后到期</span>
                </div>
                <div class="task-meta">
                  应交日期 {{ b.due_date || '近期' }}
                  <template v-if="b.paid_amount > 0"> · 已收 {{ formatMoney(b.paid_amount) }}</template>
                </div>
              </div>
            </div>
            <div class="task-money">
              <span class="money-label">尚欠</span>
              <MoneyText :value="b.outstanding" />
            </div>
            <div class="task-actions">
              <button type="button" class="btn btn-success btn-lg" @click="emit('openCollect', b)">
                <AppIcon name="banknote" />登记收款
              </button>
              <button type="button" class="btn" @click="emit('copyWechat', b.id)">
                <AppIcon name="message" />发微信催租
              </button>
            </div>
          </div>
        </div>
      </div>

      <div class="stack">
        <div class="panel">
          <div class="panel-head">
            <div class="panel-title">
              <AppIcon name="receipt" />
              <span>该抄表出账了</span>
              <span class="pill pill-amber">{{ dashboard.need_bill_rooms.length }} 户</span>
            </div>
          </div>
          <div class="panel-body">
            <EmptyState
              v-if="!dashboard.need_bill_rooms.length"
              kind="noTodo"
              title="本月都出完账了"
              sub="没有需要抄表的房间"
            />
            <div v-for="r in dashboard.need_bill_rooms" v-else :key="r.id" class="task task--soon">
              <div class="task-main">
                <div class="door">{{ r.room_no }}</div>
                <div>
                  <div class="task-title">
                    <span>{{ r.tenant_name }}</span>
                    <span v-if="r.days_to_bill !== null" class="pill pill-amber">
                      {{ r.days_to_bill >= 0 ? `${r.days_to_bill} 天后交租` : `已过交租日 ${-r.days_to_bill} 天` }}
                    </span>
                  </div>
                  <div class="task-meta">
                    每月 {{ r.pay_day }} 日交租 · {{ r.pay_cycle_label }} · 月租 {{ formatMoney(r.monthly_rent) }}
                  </div>
                </div>
              </div>
              <div class="task-actions">
                <button type="button" class="btn btn-primary" @click="emit('goBilling', r.room_no)">
                  <AppIcon name="receipt" />去抄表出账
                </button>
              </div>
            </div>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head">
            <div class="panel-title">
              <AppIcon name="calendar" />
              <span>合同快到期了</span>
              <span class="pill pill-amber">{{ dashboard.expiring_rooms.length }} 户</span>
            </div>
          </div>
          <div class="panel-body">
            <EmptyState
              v-if="!dashboard.expiring_rooms.length"
              kind="noTodo"
              title="近期没有合同到期"
              sub="租约都还稳着"
            />
            <div v-for="r in dashboard.expiring_rooms" v-else :key="r.id" class="task task--calm">
              <div class="task-main">
                <div class="door">{{ r.room_no }}</div>
                <div>
                  <div class="task-title">
                    <span>{{ r.tenant_name }}</span>
                    <span class="pill pill-amber">
                      {{ (r.expiring_days ?? 0) >= 0 ? `剩 ${r.expiring_days} 天到期` : `已超期 ${-(r.expiring_days ?? 0)} 天` }}
                    </span>
                  </div>
                  <div class="task-meta">合同到期日 {{ r.end_date }}</div>
                </div>
              </div>
              <div class="task-actions">
                <button type="button" class="btn btn-soft" @click="emit('openRenew', r)">
                  <AppIcon name="pen" />一键续签
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
