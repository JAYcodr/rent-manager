<script setup lang="ts">
import { computed, reactive, watch } from 'vue'
import type { RoomItem } from '../types/models'
import { localTodayIso } from '../utils/format'
import AppIcon from './AppIcon.vue'
import ModalDialog from './ModalDialog.vue'

const props = defineProps<{
  simple?: boolean
  open: boolean
  editRoom?: RoomItem | null
}>()
const emit = defineEmits<{
  close: []
  submit: [payload: Record<string, unknown>, editRoomId?: number]
}>()

const isEdit = computed(() => Boolean(props.editRoom))

const quick = computed(() => props.simple && !isEdit.value)
const form = reactive({
  room_no: '',
  status: '在租',
  tenant_name: '',
  phone: '',
  monthly_rent: 2000,
  deposit: 2000,
  pay_cycle: 1,
  fixed_fee: 50,
  fixed_fee_note: '',
  water_price: 4.5,
  hot_water_price: 22,
  electric_price: 0.85,
  start_date: localTodayIso(),
  next_pay_date: localTodayIso(),
  end_date: '',
  init_water: '' as string | number,
  init_hot_water: '' as string | number,
  init_electric: '' as string | number,
  notes: '',
})

watch(
  () => [props.open, props.editRoom?.id],
  ([isOpen]) => {
    if (!isOpen) return
    const r = props.editRoom
    if (r) {
      form.room_no = r.room_no
      form.status = r.status
      form.tenant_name = r.tenant_name || ''
      form.phone = r.phone || ''
      form.monthly_rent = r.monthly_rent
      form.deposit = r.deposit
      form.pay_cycle = r.pay_cycle_months || 1
      form.fixed_fee = r.fixed_fee
      form.fixed_fee_note = r.fixed_fee_note || ''
      form.water_price = r.water_price
      form.hot_water_price = r.hot_water_price
      form.electric_price = r.electric_price
      form.start_date = r.start_date || ''
      form.next_pay_date = r.next_pay_date || ''
      form.end_date = r.end_date || ''
      form.init_water = ''
      form.init_hot_water = ''
      form.init_electric = ''
      form.notes = r.notes || ''
    } else {
      form.room_no = ''
      form.status = '在租'
      form.tenant_name = ''
      form.phone = ''
      form.monthly_rent = quick.value ? 0 : 2000
      form.deposit = quick.value ? 0 : 2000
      form.pay_cycle = 1
      form.fixed_fee = quick.value ? 0 : 50
      form.fixed_fee_note = ''
      form.water_price = quick.value ? 0 : 4.5
      form.hot_water_price = quick.value ? 0 : 22
      form.electric_price = quick.value ? 0 : 0.85
      form.start_date = localTodayIso()
      form.next_pay_date = localTodayIso()
      form.end_date = ''
      form.init_water = ''
      form.init_hot_water = ''
      form.init_electric = ''
      form.notes = ''
    }
  }
)

function onConfirm() {
  if (!form.room_no.trim()) return
  const payload: Record<string, unknown> = {
    room_no: form.room_no.trim(),
    status: form.status,
    tenant_name: form.tenant_name.trim(),
    phone: form.phone.trim(),
    monthly_rent: form.monthly_rent,
    deposit: form.deposit,
    pay_cycle: form.pay_cycle,
    fixed_fee: form.fixed_fee,
    fixed_fee_note: form.fixed_fee_note.trim(),
    water_price: form.water_price,
    hot_water_price: form.hot_water_price,
    electric_price: form.electric_price,
    start_date: form.start_date,
    next_pay_date: form.next_pay_date,
    end_date: form.end_date,
    notes: form.notes.trim(),
  }
  if (!isEdit.value && form.status === '在租') {
    if (form.init_water !== '' && form.init_water !== null) payload.init_water = Number(form.init_water)
    if (form.init_hot_water !== '' && form.init_hot_water !== null) payload.init_hot_water = Number(form.init_hot_water)
    if (form.init_electric !== '' && form.init_electric !== null) payload.init_electric = Number(form.init_electric)
  }
  emit('submit', payload, props.editRoom?.id)
}
</script>

<template>
  <ModalDialog :open="open" :title="isEdit ? `编辑房间 · ${editRoom?.room_no} 室` : '新增房间'" @close="emit('close')">
    <div class="form-grid">
      <div class="field">
        <label for="newRoomNo">房间号（必填）</label>
        <input id="newRoomNo" v-model="form.room_no" type="text" placeholder="例如：302" autofocus />
      </div>
      <div class="field">
        <label for="newRoomStatus">当前状态</label>
        <select id="newRoomStatus" v-model="form.status" :disabled="isEdit && editRoom?.status === '在租'">
          <option value="在租">在租</option>
          <option value="空置">空置</option>
        </select>
        <div v-if="isEdit && editRoom?.status === '在租'" class="field-hint field-hint--muted">
          如需变为空置，请使用「办理退租」以完成押金与账单结算
        </div>
      </div>
      <template v-if="form.status === '在租'">
        <div class="field">
          <label for="newTenant">租客姓名</label>
          <input id="newTenant" v-model="form.tenant_name" type="text" placeholder="例如：张伟" />
        </div>
      </template>
      <div class="field">
        <label for="newRent">月租金（元，在租必填）</label>
        <input id="newRent" v-model.number="form.monthly_rent" type="number" step="10" />
      </div>
      <div class="field">
        <label for="newDeposit">押金（元）</label>
        <input id="newDeposit" v-model.number="form.deposit" type="number" step="10" />
      </div>
      <div class="field">
        <label for="newCycle">付款周期</label>
        <select id="newCycle" v-model.number="form.pay_cycle">
          <option :value="1">月付</option>
          <option :value="3">季付（3 个月）</option>
          <option :value="6">半年付（6 个月）</option>
          <option :value="12">年付（12 个月）</option>
        </select>
      </div>
      <template v-if="form.status === '在租'">
        <div class="field">
          <label for="newStartDate">哪天开始租</label>
          <input id="newStartDate" v-model="form.start_date" type="date" />
        </div>
        <div class="field">
          <label for="newNextPay">下次交租日</label>
          <input id="newNextPay" v-model="form.next_pay_date" type="date" />
        </div>
      </template>
      <details :key="String(open)" class="field--full" :open="!quick">
        <summary style="cursor:pointer;padding:10px 0">水电单价、表底、杂费和更多资料</summary>
        <p v-if="quick">不填就只算房租。要算水电，请填写单价和入住时的表数。</p>
        <div class="form-grid">
      <div class="field">
        <label for="newFixed">固定杂费（元）</label>
        <input id="newFixed" v-model.number="form.fixed_fee" type="number" step="1" />
      </div>
      <div class="field">
        <label for="newColdPrice">冷水单价（元/吨）</label>
        <input id="newColdPrice" v-model.number="form.water_price" type="number" step="0.1" />
      </div>
      <div class="field">
        <label for="newHotPrice">热水单价（元/吨）</label>
        <input id="newHotPrice" v-model.number="form.hot_water_price" type="number" step="0.5" />
      </div>
      <div class="field">
        <label for="newElecPrice">电费单价（元/度）</label>
        <input id="newElecPrice" v-model.number="form.electric_price" type="number" step="0.01" />
      </div>
      <template v-if="form.status === '在租'">
        <div class="field">
          <label for="newPhone">联系电话</label>
          <input id="newPhone" v-model="form.phone" type="text" placeholder="例如：138-0000-0000" />
        </div>
        <div class="field">
          <label for="newEndDate">合同到期日（可选）</label>
          <input id="newEndDate" v-model="form.end_date" type="date" />
        </div>
        <template v-if="!isEdit">
          <div class="field">
            <label for="newInitCold">初始冷水表底数（吨，可选）</label>
            <input id="newInitCold" v-model="form.init_water" type="number" step="0.1" placeholder="例如：120.5" />
          </div>
          <div class="field">
            <label for="newInitHot">初始热水表底数（吨，可选）</label>
            <input id="newInitHot" v-model="form.init_hot_water" type="number" step="0.1" placeholder="例如：45.0" />
          </div>
          <div class="field">
            <label for="newInitElec">初始电表底数（度，可选）</label>
            <input id="newInitElec" v-model="form.init_electric" type="number" step="0.1" placeholder="例如：1050.0" />
          </div>
        </template>
      </template>
      <div class="field field--full">
        <label for="newNotes">房间备注（可选，如家具清单/特殊约定）</label>
        <input id="newNotes" v-model="form.notes" type="text" placeholder="例如：含空调、洗衣机，物业费另算" />
      </div>
        </div>
      </details>
    </div>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">取消</button>
      <button type="button" class="btn btn-primary btn-lg" :disabled="!form.room_no.trim() || (quick && form.status === '在租' && !(form.monthly_rent > 0))" @click="onConfirm">
        <AppIcon name="check" />{{ isEdit ? '保存修改' : '保存房间' }}
      </button>
    </template>
  </ModalDialog>
</template>
