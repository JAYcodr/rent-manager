<script setup lang="ts">
import { ref, watch } from 'vue'
import { localTodayIso } from '../utils/format'
import ModalDialog from './ModalDialog.vue'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{
  close: []
  submit: [payload: { expense_date: string; amount: number; category: string; note: string }]
}>()

const note = ref('')
const amount = ref<number | null>(null)
const category = ref('维修')
const expenseDate = ref(localTodayIso())

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      note.value = ''
      amount.value = null
      category.value = '维修'
      expenseDate.value = localTodayIso()
    }
  }
)

function onConfirm() {
  if (!note.value.trim() || !amount.value || amount.value <= 0) return
  emit('submit', {
    expense_date: expenseDate.value,
    amount: Number(amount.value),
    category: category.value,
    note: note.value.trim(),
  })
}
</script>

<template>
  <ModalDialog :open="open" title="记一笔房东支出" @close="emit('close')">
    <div class="field">
      <label for="expTitle">花了什么钱？（如：换水龙头、公区保洁）</label>
      <input id="expTitle" v-model="note" type="text" placeholder="例如：501 室修空调" autofocus />
    </div>
    <div class="form-grid">
      <div class="field">
        <label for="expAmt">支出金额（元）</label>
        <input id="expAmt" v-model.number="amount" type="number" step="0.01" placeholder="例如：180" />
      </div>
      <div class="field">
        <label for="expCat">支出类别</label>
        <select id="expCat" v-model="category">
          <option value="维修">维修</option>
          <option value="保洁">保洁</option>
          <option value="物业">物业</option>
          <option value="水电公摊">水电公摊</option>
          <option value="其他">其他</option>
        </select>
      </div>
    </div>
    <div class="field">
      <label for="expDate">支出日期</label>
      <input id="expDate" v-model="expenseDate" type="date" />
    </div>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">取消</button>
      <button
        type="button"
        class="btn btn-primary btn-lg"
        :disabled="!note.trim() || !amount || amount <= 0"
        @click="onConfirm"
      >
        保存这笔支出
      </button>
    </template>
  </ModalDialog>
</template>
