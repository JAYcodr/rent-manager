<script setup lang="ts">
import { ref, watch } from 'vue'
import { api, type RentQuote } from '../api/bridge'
import { formatMoney } from '../utils/format'

const props = defineProps<{ roomId: number; month: string; initialStart?: string; initialEnd?: string }>()
const quote = defineModel<RentQuote | null>({ required: true })
const start = ref(props.initialStart || '')
const end = ref(props.initialEnd || '')
const error = ref('')
let initial = !start.value && !end.value

// 日期连续变化时，过期的异步报价不能覆盖当前租期。
watch([start, end], async (_, __, onCleanup) => {
  let stale = false
  onCleanup(() => { stale = true })
  quote.value = null
  error.value = ''
  if (!initial && (!start.value || !end.value || end.value < start.value)) {
    error.value = '请填写完整租期，截止日不能早于起始日'
    return
  }
  initial = false
  try {
    const result = await api.previewRentPeriod(props.roomId, props.month, start.value, end.value)
    if (stale) return
    if (!start.value) {
      start.value = result.start
      end.value = result.end
    } else quote.value = result
  } catch (e) {
    if (!stale) error.value = (e as Error).message
  }
}, { immediate: true })
</script>

<template>
  <div class="form-grid">
    <div class="field"><label>房租起始日</label><input v-model="start" type="date" aria-label="房租起始日" /></div>
    <div class="field"><label>房租截止日（含当天）</label><input v-model="end" type="date" aria-label="房租截止日" /></div>
    <div class="field field--full" aria-live="polite">
      <strong v-if="quote">{{ quote.full_months }} 个月 {{ quote.extra_days }} 天 · 房租 {{ formatMoney(quote.rent_amount) }}</strong>
      <span v-else>{{ error || '计算中…' }}</span>
      <small>按当前月租计算，零头按月租 ÷ 30 × 天数。仅本单生效。</small>
    </div>
  </div>
</template>
