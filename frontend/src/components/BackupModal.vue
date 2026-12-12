<script setup lang="ts">
import { ref, watch } from 'vue'
import type { BackupInfo } from '../types/models'
import AppIcon from './AppIcon.vue'
import ModalDialog from './ModalDialog.vue'

const props = defineProps<{
  open: boolean
  backupInfo: BackupInfo | null
  payeeName: string
}>()

const emit = defineEmits<{
  close: []
  exportBackup: []
  restoreBackup: [path?: string]
  savePayee: [name: string]
  openSignPad: []
  uploadImage: [kind: 'stamp' | 'signature']
}>()

const localPayee = ref(props.payeeName)

watch(
  () => props.payeeName,
  (val) => {
    localPayee.value = val
  }
)
</script>

<template>
  <ModalDialog :open="open" title="数据备份与收据设置" @close="emit('close')">
    <div class="note note--teal">
      <AppIcon name="shield" />
      <span>数据安全存在本地文档目录，每次关闭或升级前都会自动留备份，误删也能一键找回。</span>
    </div>

    <dl v-if="backupInfo" class="facts">
      <div class="fact" style="grid-column: 1 / -1">
        <dt>当前数据库位置</dt>
        <dd style="word-break: break-all; font-size: var(--t-sm)">{{ backupInfo.db_path }}</dd>
      </div>
    </dl>

    <div class="drawer-actions">
      <button type="button" class="btn btn-primary btn-lg" @click="emit('exportBackup')">
        <AppIcon name="download" />立即导出备份
      </button>
      <button type="button" class="btn btn-soft btn-lg" @click="emit('restoreBackup')">
        <AppIcon name="cloud" />从备份文件恢复
      </button>
    </div>

    <div class="field">
      <label for="payeeInput">收据上的收款人名称</label>
      <div style="display: flex; gap: var(--s-3)">
        <input id="payeeInput" v-model="localPayee" type="text" style="flex: 1" placeholder="例如：张房东" />
        <button type="button" class="btn btn-primary" @click="emit('savePayee', localPayee)">保存</button>
      </div>
    </div>

    <div class="drawer-actions">
      <button type="button" class="btn btn-soft" @click="emit('openSignPad')">
        <AppIcon name="pen" />手写电子签名
      </button>
      <button type="button" class="btn" @click="emit('uploadImage', 'stamp')">上传个人印章图片</button>
    </div>

    <div v-if="backupInfo?.recent_backups.length">
      <div class="panel-title" style="margin-bottom: var(--s-2)">最近自动备份</div>
      <div v-for="b in backupInfo.recent_backups" :key="b.path" class="bill-mini">
        <div>
          <div class="cell-strong" style="font-size: var(--t-sm)">{{ b.name }}</div>
          <div class="task-meta">{{ b.size_kb }} KB</div>
        </div>
        <button type="button" class="btn" @click="emit('restoreBackup', b.path)">恢复此备份</button>
      </div>
    </div>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">关闭</button>
    </template>
  </ModalDialog>
</template>
