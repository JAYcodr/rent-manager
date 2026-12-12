<script setup lang="ts">
import { computed } from 'vue'
import type { LedgerData } from '../types/models'
import { formatMoney } from '../utils/format'
import AppIcon from '../components/AppIcon.vue'
import EmptyState from '../components/EmptyState.vue'
import MoneyText from '../components/MoneyText.vue'

const props = defineProps<{
  ledger: LedgerData
}>()

const emit = defineEmits<{
  openAddExpense: []
  deleteExpense: [expenseId: number]
  yearChange: [year: number]
}>()

const W = 620
const H = 240
const padT = 34
const padB = 34
const padL = 6
const padR = 6
const plotH = H - padT - padB

const chartMax = computed(() => {
  const vals = props.ledger.monthly_history.map((d) => d.value)
  const m = Math.max(1000, ...vals)
  return m * 1.1
})

const chartBars = computed(() => {
  const data = props.ledger.monthly_history
  const step = (W - padL - padR) / Math.max(1, data.length)
  const barW = Math.min(54, step * 0.5)
  return data.map((d, i) => {
    const cx = padL + step * i + step / 2
    const h = Math.max(8, (d.value / chartMax.value) * plotH)
    const y = padT + plotH - h
    const isLast = i === data.length - 1
    return {
      ...d,
      cx,
      x: cx - barW / 2,
      y,
      barW,
      h,
      isLast,
      kText: d.value >= 1000 ? `${(d.value / 1000).toFixed(1)}k` : `${Math.round(d.value)}`,
    }
  })
})
</script>

<template>
  <div>
    <div class="kpi-grid">
      <article class="kpi kpi--paid">
        <div class="kpi-top">
          <span class="kpi-label">{{ ledger.current_month }} 实收房租</span>
          <span class="kpi-icon"><AppIcon name="banknote" /></span>
        </div>
        <div class="kpi-value"><MoneyText :value="ledger.month_kpis.paid" /></div>
        <div class="kpi-foot">
          <span class="pill pill-green">已入账</span>
          <span>按账单实际已收汇总，不重算历史</span>
        </div>
      </article>

      <article class="kpi kpi--out">
        <div class="kpi-top">
          <span class="kpi-label">{{ ledger.current_month }} 维修与支出</span>
          <span class="kpi-icon"><AppIcon name="wrench" /></span>
        </div>
        <div class="kpi-value"><MoneyText :value="ledger.month_kpis.expenses" /></div>
        <div class="kpi-foot">
          <span class="pill pill-amber">共 {{ ledger.month_kpis.expense_count }} 笔</span>
          <span>水电维修、保洁、物业杂费</span>
        </div>
      </article>

      <article class="kpi kpi--net">
        <div class="kpi-top">
          <span class="kpi-label">{{ ledger.current_month }} 净到手</span>
          <span class="kpi-icon"><AppIcon name="trendingUp" /></span>
        </div>
        <div class="kpi-value"><MoneyText :value="ledger.month_kpis.net" /></div>
        <div class="kpi-foot">
          <span class="pill pill-teal">实收 − 支出</span>
          <span>本年累计净收 {{ formatMoney(ledger.year_summary.net_income) }}</span>
        </div>
      </article>
    </div>

    <div class="grid-2">
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title"><AppIcon name="chart" />{{ ledger.year }} 年收款走势（截至 {{ ledger.current_month }}）</div>
          <span class="pill pill-ink pill-plain">单位：元</span>
        </div>
        <div class="panel-body">
          <div class="chart">
            <svg :viewBox="`0 0 ${W} ${H}`" preserveAspectRatio="xMidYMid meet" role="img" aria-label="近 6 个月实收走势">
              <defs>
                <linearGradient id="barNow" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0" stop-color="#1E9D82" />
                  <stop offset="1" stop-color="#0F766E" />
                </linearGradient>
                <linearGradient id="barPast" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0" stop-color="#B3E6D8" />
                  <stop offset="1" stop-color="#7FD3BE" />
                </linearGradient>
              </defs>
              <line
                v-for="p in [0.25, 0.5, 0.75, 1]"
                :key="p"
                class="chart-grid"
                :x1="padL"
                :x2="W - padR"
                :y1="padT + plotH * (1 - p)"
                :y2="padT + plotH * (1 - p)"
              />
              <g v-for="b in chartBars" :key="b.month">
                <rect
                  :x="b.x"
                  :y="b.y"
                  :width="b.barW"
                  :height="b.h"
                  rx="9"
                  :fill="`url(#${b.isLast ? 'barNow' : 'barPast'})`"
                />
                <text class="chart-val" :x="b.cx" :y="b.y - 10" text-anchor="middle">{{ b.kText }}</text>
                <text class="chart-lbl" :class="{ 'is-current': b.isLast }" :x="b.cx" :y="H - 10" text-anchor="middle">
                  {{ b.label }}
                </text>
              </g>
            </svg>
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div class="panel-title"><AppIcon name="wrench" />{{ ledger.year }} 年房东支出台账</div>
          <div class="chips">
            <button type="button" class="btn" aria-label="上一年" @click="emit('yearChange', ledger.year - 1)">‹</button>
            <button type="button" class="btn" aria-label="下一年" @click="emit('yearChange', ledger.year + 1)">›</button>
            <button type="button" class="btn btn-primary" @click="emit('openAddExpense')">
              <AppIcon name="plus" />记一笔支出
            </button>
          </div>
        </div>
        <div class="panel-body">
          <EmptyState
            v-if="!ledger.expenses.length"
            kind="noTodo"
            title="暂无支出记录"
            sub="维修、保洁、杂费可以记在这里，自动算净到手"
          />
          <div v-for="e in ledger.expenses" v-else :key="e.id" class="task task--expense">
            <div class="task-main" style="min-width: 0">
              <div>
                <div class="task-title">{{ e.note || e.category }}</div>
                <div class="task-meta">{{ e.expense_date }} · {{ e.category }}</div>
              </div>
            </div>
            <div class="task-money">
              <span class="money-label">支出</span>
              <MoneyText :value="e.amount" />
            </div>
            <div class="task-actions">
              <button type="button" class="btn" @click="emit('deleteExpense', e.id)">删除</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
