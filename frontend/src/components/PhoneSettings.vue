<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, type PhoneConfig, type PhoneState } from '../api/bridge'
import ModalDialog from './ModalDialog.vue'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: []; changed: [] }>()
const form = ref<PhoneConfig>()
const state = ref<PhoneState>()
const preview = ref('')
const original = ref('')
const code = ref('')
const reveal = ref(false)
const sample = ref(false)
const busy = ref(false)
const result = ref('')
const failed = ref(false)
const confirming = ref(false)
const clean = computed(() => !code.value && original.value === JSON.stringify(form.value))
const recipient = computed(() => form.value?.receiver_email.trim() || form.value?.sender_email.trim())
async function load() {
  const data = await api.phoneSettings()
  form.value = data.config
  state.value = data.state
  preview.value = data.preview
  original.value = JSON.stringify(data.config)
  code.value = ''
  reveal.value = false
}
watch(() => props.open, async open => {
  code.value = ''
  reveal.value = sample.value = confirming.value = failed.value = false
  result.value = ''
  form.value = undefined
  if (!open) return
  try { await load() } catch (e) { failed.value = true; result.value = (e as Error).message }
})
async function act(action: 'save' | 'test' | 'send') {
  if (!form.value || busy.value) return
  busy.value = true
  confirming.value = failed.value = false
  result.value = action === 'save' ? '保存中…' : '正在联系 QQ 邮箱…'
  try {
    result.value = await api.phoneAction(action, action === 'send' ? {} : { ...form.value, auth_code: code.value })
    if (action !== 'test') {
      emit('changed')
      await load()
    }
  } catch (e) {
    failed.value = true
    result.value = (e as Error).message
  } finally { busy.value = false }
}
</script>

<template>
  <ModalDialog :open="open" title="手机通知设置" @close="!busy && emit('close')">
    <iframe v-if="sample" title="大字邮件示例" sandbox="" :srcdoc="preview" />
    <div v-else-if="form" class="phone">
      <template v-if="confirming">
        <strong>现在发给 {{ recipient }}？</strong>
        <p>将发送真实房号、租客姓名、日期和金额。会跳过 7 天间隔，今天发过也会再发，并从今天重新计时。</p>
      </template>
      <template v-else>
        <label class="check"><input type="checkbox" v-model="form.enabled" />开启收租提醒</label>
        <div class="hint">到期提醒一次，未处理的每隔 7 天再提醒。同一天合发一封。软件需保持运行，可最小化。</div>
        <div class="field">
          <label for="mailFrom">发件 QQ 邮箱</label>
          <input id="mailFrom" v-model.trim="form.sender_email" type="email" placeholder="填写完整邮箱地址" />
        </div>
        <div class="field">
          <label for="mailCode">SMTP 授权码（不是 QQ 密码）</label>
          <div class="code">
            <input id="mailCode" v-model="code" :type="reveal ? 'text' : 'password'" autocomplete="new-password"
              :placeholder="form.has_code ? '已保存，换邮箱需重新填写' : '粘贴邮箱生成的授权码'" />
            <button class="btn" @click="reveal = !reveal">{{ reveal ? '隐藏' : '显示' }}</button>
          </div>
        </div>
        <div class="field">
          <label for="mailTo">发给谁（留空发给自己）</label>
          <input id="mailTo" v-model.trim="form.receiver_email" type="email" placeholder="微信绑定的 QQ 邮箱" />
        </div>
        <details>
          <summary>怎样获取授权码、在微信接收？</summary>
          <p>发件人在 QQ 邮箱网页版设置里开启 POP3/SMTP，生成授权码。收件人在微信「我 → 设置 → 通用 → 辅助功能 → QQ 邮箱提醒」检查绑定和通知。</p>
          <p>授权码会以明文保存在本机通知配置中，请勿分享。测试只发虚构示例。</p>
        </details>
        <div class="form-grid">
          <div class="field"><label for="mailTime">每天几点检查</label><input type="time" id="mailTime" v-model="form.send_time" /></div>
          <label class="check"><input type="checkbox" v-model="form.skip_if_empty" />没事就不发</label>
        </div>
        <details>
          <summary>交租提前 {{ form.pay_days }} 天 · 合同提前 {{ form.contract_days }} 天</summary>
          <div class="form-grid">
            <div class="field"><label for="payDays">交租提前天数（0 为到期再提醒）</label><input type="number" min="0" id="payDays" v-model.number="form.pay_days" /></div>
            <div class="field"><label for="contractDays">合同提前天数</label><input type="number" min="0" id="contractDays" v-model.number="form.contract_days" /></div>
          </div>
        </details>
        <div class="hint" v-if="state?.last_attempt_time">上次检查 {{ state.last_attempt_time }} · {{ state.last_result }}</div>
        <button v-if="form.enabled && clean" class="btn" :disabled="busy" @click="confirming = true">立即检查并推送一次</button>
      </template>
    </div>
    <template #footer>
      <div class="foot">
        <div v-if="result" role="status" :class="{ failed }">{{ result }}</div>
        <small v-if="!sample && !confirming">测试只发虚构示例。授权码以明文保存在本机。</small>
        <div class="buttons">
          <button v-if="sample" class="btn" @click="sample = false">返回设置</button>
          <template v-else-if="confirming">
            <button class="btn" @click="confirming = false">取消</button>
            <button class="btn btn-primary" @click="act('send')">确认发送</button>
          </template>
          <template v-else>
            <button class="btn" :disabled="busy || !form" @click="act('test')">发送测试通知</button>
            <button class="btn btn-soft" :disabled="busy || !form" @click="sample = true">预览邮件</button>
            <button class="btn btn-primary" :disabled="busy || !form" @click="act('save')">保存设置</button>
          </template>
        </div>
      </div>
    </template>
  </ModalDialog>
</template>

<style scoped>
.phone,.foot { display:grid; gap:14px; width:100%; }
.hint,details { color:#355b53; line-height:1.55; }
summary { cursor:pointer; font-weight:600; }
.code,.buttons { display:flex; gap:8px; justify-content:flex-end; }
.code input { min-width:0; flex:1; }
.buttons { flex-wrap:wrap; }
[role=status] { color:#105d4b; overflow-wrap:anywhere; }
[role=status].failed { color:#a72b17; }
iframe { display:block; margin:auto; width:min(100%,390px); height:60vh; border:0; }
</style>
