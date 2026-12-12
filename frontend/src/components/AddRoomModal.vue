<script setup lang="ts">
import { reactive, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import ModalDialog from './ModalDialog.vue'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{
  close: []
  submit: [payload: Record<string, unknown>]
}>()

const form = reactive({
  room_no: '',
  status: '在租',
  tenant_name: '',
  phone: '',
  monthly_rent: 2000,
  deposit: 2000,
  pay_cycle: 1,
  fixed_fee: 50,
  water_price: 4.5,
  hot_water_price: 22,
  electric_price: 0.85,
  next_pay_date: new Date().toISOString().slice(0, 10),
  end_date: '',
})

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      form.room_no = ''
      form.status = '在租'
      form.tenant_name = ''
      form.phone = ''
      form.monthly_rent = 2000
      form.deposit = 2000
      form.pay_cycle = 1
      form.fixed_fee = 50
      form.water_price = 4.5
      form.hot_water_price = 22
      form.electric_price = 0.85
      form.next_pay_date = new Date().toISOString().slice(0, 10)
      form.end_date = ''
    }
  }
)

function onConfirm() {
  if (!form.room_no.trim()) return
  emit('submit', { ...form, room_no: form.room_no.trim(), tenant_name: form.tenant_name.trim(), phone: form.phone.trim() })
}
</script>

<template>
  <ModalDialog :open="open" title="新增房间" @close="emit('close')">
    <div class="form-grid">
      <div class="field">
        <label for="newRoomNo">房间号（必填）</label>
        <input id="newRoomNo" v-model="form.room_no" type="text" placeholder="例如：302" autofocus />
      </div>
      <div class="field">
        <label for="newRoomStatus">当前状态</label>
        <select id="newRoomStatus" v-model="form.status">
          <option value="在租">在租</option>
          <option value="空置">空置</option>
        </select>
      </div>
      <template v-if="form.status === '在租'">
        <div class="field">
          <label for="newTenant">租客姓名</label>
          <input id="newTenant" v-model="form.tenant_name" type="text" placeholder="例如：张伟" />
        </div>
        <div class="field">
          <label for="newPhone">联系电话</label>
          <input id="newPhone" v-model="form.phone" type="text" placeholder="例如：138-0000-0000" />
        </div>
      </template>
      <div class="field">
        <label for="newRent">月租金（元）</label>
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
      <div class="field">
        <label for="newFixed">每月固定杂费（元）</label>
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
          <label for="newNextPay">下次交租日</label>
          <input id="newNextPay" v-model="form.next_pay_date" type="date" />
        </div>
        <div class="field">
          <label for="newEndDate">合同到期日（可选）</label>
          <input id="newEndDate" v-model="form.end_date" type="date" />
        </div>
      </template>
    </div>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">取消</button>
      <button type="button" class="btn btn-primary btn-lg" :disabled="!form.room_no.trim()" @click="onConfirm">
        <AppIcon name="check" />保存房间
      </button>
    </template>
  </ModalDialog>
</template>
