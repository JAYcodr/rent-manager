<script setup lang="ts">
import { reactive, watch } from 'vue'
import type { RoomItem } from '../types/models'
import { addMonthsIso } from '../utils/format'
import AppIcon from './AppIcon.vue'
import ModalDialog from './ModalDialog.vue'

const props = defineProps<{
  open: boolean
  room: RoomItem | null
}>()

const emit = defineEmits<{
  close: []
  submit: [roomId: number, payload: Record<string, unknown>]
}>()

const form = reactive({
  tenant_name: '',
  phone: '',
  monthly_rent: 2000,
  deposit: 2000,
  start_date: '',
  end_date: '',
  next_pay_date: '',
  water: null as number | null,
  hot_water: null as number | null,
  electric: null as number | null,
})

watch(
  () => props.room,
  (r) => {
    if (!r) return
    const today = new Date().toISOString().slice(0, 10)
    form.tenant_name = ''
    form.phone = ''
    form.monthly_rent = r.monthly_rent || 2000
    form.deposit = r.deposit || r.monthly_rent || 2000
    form.start_date = today
    form.end_date = addMonthsIso(today, 12)
    form.next_pay_date = addMonthsIso(today, r.pay_cycle_months || 1)
    form.water = r.cold_reading
    form.hot_water = r.hot_reading
    form.electric = r.elec_reading
  },
  { immediate: true }
)

function onConfirm() {
  if (!props.room || !form.tenant_name.trim()) return
  emit(
    'submit',
    props.room.id,
    {
      ...form,
      tenant_name: form.tenant_name.trim(),
      phone: form.phone.trim(),
    }
  )
}
</script>

<template>
  <ModalDialog
    :open="open"
    :title="room ? `登记新租客入住 · ${room.room_no} 室` : '登记新租客入住'"
    @close="emit('close')"
  >
    <div class="note note--teal">
      <AppIcon name="info" />
      <span>入住时会锁定初始水电底数，以后抄表自动从本次底数开始算。</span>
    </div>

    <div class="form-grid">
      <div class="field">
        <label for="inTenant">新租客姓名（必填）</label>
        <input id="inTenant" v-model="form.tenant_name" type="text" placeholder="例如：周明" autofocus />
      </div>
      <div class="field">
        <label for="inPhone">联系电话</label>
        <input id="inPhone" v-model="form.phone" type="text" placeholder="例如：138-6677-8899" />
      </div>
      <div class="field">
        <label for="inRent">月租金（元）</label>
        <input id="inRent" v-model.number="form.monthly_rent" type="number" step="10" />
      </div>
      <div class="field">
        <label for="inDeposit">押金（元）</label>
        <input id="inDeposit" v-model.number="form.deposit" type="number" step="10" />
      </div>
      <div class="field">
        <label for="inStart">起租日</label>
        <input id="inStart" v-model="form.start_date" type="date" />
      </div>
      <div class="field">
        <label for="inEnd">合同到期日</label>
        <input id="inEnd" v-model="form.end_date" type="date" />
      </div>
      <div class="field">
        <label for="inNextPay">下次交租日</label>
        <input id="inNextPay" v-model="form.next_pay_date" type="date" />
      </div>
      <div class="field">
        <label for="inInitCold">初始冷水表底数（吨）</label>
        <input id="inInitCold" v-model.number="form.water" type="number" step="0.1" />
      </div>
      <div class="field">
        <label for="inInitHot">初始热水表底数（吨）</label>
        <input id="inInitHot" v-model.number="form.hot_water" type="number" step="0.1" />
      </div>
      <div class="field">
        <label for="inInitElec">初始电表底数（度）</label>
        <input id="inInitElec" v-model.number="form.electric" type="number" step="0.1" />
      </div>
    </div>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">取消</button>
      <button type="button" class="btn btn-primary btn-lg" :disabled="!form.tenant_name.trim()" @click="onConfirm">
        <AppIcon name="check" />确认入住
      </button>
    </template>
  </ModalDialog>
</template>
