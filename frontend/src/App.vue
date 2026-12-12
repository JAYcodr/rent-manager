<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api, waitForPywebview } from './api/bridge'
import type {
  BackupInfo,
  BillItem,
  DashboardData,
  LedgerData,
  ReceiptPrefs,
  RoomItem,
} from './types/models'
import { formatMoney, localCurrentMonth, localTodayIso } from './utils/format'
import PhoneSettings from './components/PhoneSettings.vue'
import RentBook from './views/RentBook.vue'
import AddRoomModal from './components/AddRoomModal.vue'
import AppIcon from './components/AppIcon.vue'
import BackupModal from './components/BackupModal.vue'
import CheckoutModal from './components/CheckoutModal.vue'
import CollectModal from './components/CollectModal.vue'
import ConfirmModal from './components/ConfirmModal.vue'
import ExpenseModal from './components/ExpenseModal.vue'
import MoveInModal from './components/MoveInModal.vue'
import ReceiptModal from './components/ReceiptModal.vue'
import RenewModal from './components/RenewModal.vue'
import RoomDrawer from './components/RoomDrawer.vue'
import SignaturePadModal from './components/SignaturePadModal.vue'
import BillingView from './views/BillingView.vue'
import HomeView from './views/HomeView.vue'
import LedgerView from './views/LedgerView.vue'
import RoomsView from './views/RoomsView.vue'

type PageId = 'home' | 'rooms' | 'billing' | 'ledger'

const phoneOpen = ref(false)
const phoneLabel = ref('手机通知')
let phoneTimer: number | undefined
async function refreshPhone() {
  try {
    const state = await api.phoneStatus()
    phoneLabel.value = !state.enabled ? '手机通知 · 未开启'
      : state.last_result.startsWith('失败') ? '手机通知 · 发送失败'
      : '手机通知 · 已开启 ' + state.send_time
  } catch { phoneLabel.value = '手机通知 · 请检查设置' }
}
onUnmounted(() => window.clearInterval(phoneTimer))

const simple = ref(true)
const loaded = ref(false)
const postponing = ref(false)
const currentPage = ref<PageId>('home')
const fontSize = ref<'std' | 'lg' | 'xl'>('lg')
const ready = ref(false)
const loadError = ref('')

const dashboard = ref<DashboardData>({
  today: localTodayIso(),
  today_chinese: '',
  current_month: localCurrentMonth(),
  kpis: {
    paid_this_month: 0,
    unpaid_amount: 0,
    unpaid_count: 0,
    collection_rate: 100,
    occupied_count: 0,
    vacant_count: 0,
    total_rooms: 0,
  },
  unpaid_bills: [],
  need_bill_rooms: [],
  expiring_rooms: [],
  todo_total: 0,
})
const rooms = ref<RoomItem[]>([])
const billingContext = ref<{ bill_month: string; occupied_rooms: RoomItem[]; recent_bills: BillItem[] }>({
  bill_month: localCurrentMonth(),
  occupied_rooms: [],
  recent_bills: [],
})
const ledger = ref<LedgerData>({
  year: new Date().getFullYear(),
  current_month: localCurrentMonth(),
  month_kpis: { paid: 0, expenses: 0, net: 0, expense_count: 0 },
  year_summary: { year: new Date().getFullYear(), collected: 0, outstanding: 0, expenses: 0, net_income: 0 },
  expenses: [],
  monthly_history: [],
})
const receiptPrefs = ref<ReceiptPrefs>({
  payee_name: '房东',
  qr_data_uri: '',
  stamp_data_uri: '',
  signature_data_uri: '',
})
const backupInfo = ref<BackupInfo | null>(null)

// 弹窗状态
const collectBill = ref<BillItem | null>(null)
const drawerRoom = ref<RoomItem | null>(null)
const drawerBills = ref<BillItem[]>([])
const drawerHistoryCounts = ref<Record<string, number>>({})
const editRoomTarget = ref<RoomItem | null>(null)
const renewRoomTarget = ref<RoomItem | null>(null)
const checkoutRoomTarget = ref<RoomItem | null>(null)
const moveInRoomTarget = ref<RoomItem | null>(null)
const showAddRoom = ref(false)
const showAddExpense = ref(false)
const showBackup = ref(false)
const showSignPad = ref(false)
const receiptBill = ref<BillItem | null>(null)
const billingTargetRoomNo = ref('')
const selectedBillingMonth = ref(localCurrentMonth())
const selectedLedgerYear = ref(new Date().getFullYear())
const batchBusy = ref(false)
const collectBusy = ref(false)

// 二次确认弹窗状态（防误删、防误恢复）
const confirmState = ref<{
  open: boolean
  title: string
  message: string
  confirmText: string
  danger: boolean
  onConfirm: (() => Promise<void>) | null
}>({
  open: false,
  title: '',
  message: '',
  confirmText: '确认',
  danger: true,
  onConfirm: null,
})

function askConfirm(opts: {
  title: string
  message: string
  confirmText?: string
  danger?: boolean
  onConfirm: () => Promise<void>
}) {
  confirmState.value = {
    open: true,
    title: opts.title,
    message: opts.message,
    confirmText: opts.confirmText || '确认继续',
    danger: opts.danger ?? true,
    onConfirm: opts.onConfirm,
  }
}

async function runConfirm() {
  const fn = confirmState.value.onConfirm
  confirmState.value.open = false
  confirmState.value.onConfirm = null
  if (fn) await fn()
}

// Toast + Undo
const toastMsg = ref('')
const toastVisible = ref(false)
const lastUndoFn = ref<(() => Promise<void>) | null>(null)
let toastTimer: number | null = null

function showToast(msg: string, undoFn?: () => Promise<void>) {
  toastMsg.value = msg
  lastUndoFn.value = undoFn ?? null
  toastVisible.value = true
  if (toastTimer !== null) window.clearTimeout(toastTimer)
  toastTimer = window.setTimeout(() => {
    toastVisible.value = false
    lastUndoFn.value = null
  }, undoFn ? 20000 : 3500)
}

async function runUndo() {
  const fn = lastUndoFn.value
  lastUndoFn.value = null
  toastVisible.value = false
  if (fn) {
    try { await fn() }
    catch (e) { showToast(e instanceof Error ? e.message : '撤回失败，请核对账本') }
  }
}

function applyFont(size: 'std' | 'lg' | 'xl', persist = true) {
  fontSize.value = size
  const root = document.documentElement
  root.classList.remove('font-std', 'font-xl')
  if (size !== 'lg') root.classList.add(`font-${size}`)
  if (persist && ready.value) {
    api.saveUiPrefs({ font_size: size }).catch(() => {})
  }
}

const fontLabel = computed(() => {
  if (fontSize.value === 'std') return '标准字号'
  if (fontSize.value === 'xl') return '特大字号'
  return '大字（推荐）'
})

const pageMeta = computed(() => {
  const todayStr = dashboard.value.today_chinese || dashboard.value.today
  const map: Record<PageId, [string, string]> = {
    home: simple.value ? ['收租本', todayStr + ' · 点房号看明细'] : ['今日待办', `${todayStr} · 一眼看清今天谁该交钱、谁该出账`],
    rooms: ['全部房间', '点任意门牌号，就能查看这个房间的收款、抄表、续签和退租'],
    billing: simple.value ? ['算房租水电', '先核对房号和金额，保存后再记收到了多少钱'] : ['抄表与出账', '左边填水电表数，右边直接看收据效果，算完一键发微信'],
    ledger: ['收支账本', '本月收了多少、花了多少、净到手多少，清清楚楚'],
  }
  return map[currentPage.value]
})

function switchPage(page: PageId) {
  if (page !== 'billing') billingTargetRoomNo.value = ''
  currentPage.value = page
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

function goBillingWithRoom(roomNo: string) {
  billingTargetRoomNo.value = roomNo
  switchPage('billing')
}

async function refreshAll() {
  const [dash, roomList, billCtx, ledgerData, recPrefs] = await Promise.all([
    api.getDashboard(),
    api.listRooms(),
    api.getBillingContext(selectedBillingMonth.value),
    api.getLedger(selectedLedgerYear.value),
    api.getReceiptPrefs(),
  ])
  dashboard.value = dash
  rooms.value = roomList
  billingContext.value = billCtx
  ledger.value = ledgerData
  receiptPrefs.value = recPrefs
  loaded.value = true
}

onMounted(async () => {
  const ok = await waitForPywebview()
  if (!ok) {
    loadError.value = '未检测到桌面端桥接服务，请通过 python desktop_app.py 启动租房管家。'
    return
  }
  ready.value = true
  void refreshPhone()
  phoneTimer = window.setInterval(refreshPhone, 60000)
  try {
    const uiPrefs = await api.getUiPrefs()
    applyFont(uiPrefs.font_size || 'lg', false)
  } catch {
    applyFont('lg', false)
  }
  try {
    await refreshAll()
  } catch (err) {
    loadError.value = err instanceof Error ? err.message : String(err)
  }
})

// ── 业务操作 ──
async function openRoomDrawer(room: RoomItem) {
  try {
    const detail = await api.getRoomDetail(room.id)
    drawerRoom.value = detail.room
    drawerBills.value = detail.bills
    drawerHistoryCounts.value = detail.history_counts || {}
  } catch (err) {
    showToast(err instanceof Error ? err.message : '读取房间详情失败')
  }
}

async function handleCopyWechat(billId: number) {
  try {
    const text = await api.getWechatText(billId)
    await api.copyToClipboard(text)
    showToast('已复制微信催租通知文案，直接粘贴发给租客即可！')
  } catch (err) {
    showToast(err instanceof Error ? err.message : '复制失败')
  }
}

async function safeRefresh(): Promise<boolean> {
  try {
    await refreshAll()
    return true
  } catch {
    return false
  }
}

async function handleCollectSubmit(payload: {
  billId: number
  amount: number
  waiveAmount: number
  advanceNextPay: boolean
  paymentMethod: string
}) {
  if (collectBusy.value) return
  collectBusy.value = true
  try {
    const room = collectBill.value?.room_no || ''
    const res = await api.recordPayment(
      payload.billId,
      payload.amount,
      payload.waiveAmount,
      payload.advanceNextPay,
      payload.paymentMethod
    )
    collectBill.value = null
    const okRefresh = await safeRefresh()
    const suffix = okRefresh ? '' : '（界面刷新失败，请稍后重新打开页面）'
    showToast(
      `${room} 室已收 ${formatMoney(payload.amount)}${res.settled ? '（已结清）' : ''}${suffix}`,
      async () => {
        await api.undoLastCollection(res.undo_token)
        showToast(await safeRefresh() ? '已撤回刚才这一笔' : '已撤回，请重新打开账本')
      }
    )
  } catch (err) {
    showToast(err instanceof Error ? err.message : '收款失败')
  } finally {
    collectBusy.value = false
  }
}

function handleUndoPayment(billId: number) {
  askConfirm({
    title: '撤销整张账单的收款？',
    message: '本单之前分次收到的钱和抹零都会撤销，整张账单将变回未收。',
    confirmText: '撤销整单收款',
    onConfirm: () => undoWholeBill(billId),
  })
}

async function undoWholeBill(billId: number) {
  try {
    await api.undoBillPayment(billId)
    const okRefresh = await safeRefresh()
    showToast(
      okRefresh
        ? '已撤销这笔账单的收款状态，重新记为未收'
        : '已撤销收款，但刷新列表失败，请稍后刷新'
    )
  } catch (err) {
    showToast(err instanceof Error ? err.message : '撤销失败')
  }
}

async function handleCreateBill(payload: Record<string, unknown>, copyWechat: boolean) {
  let res: { bill_id: number; reading_id: number; bill: BillItem }
  try {
    res = await api.createBill(payload)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '生成账单失败')
    return
  }
  const okRefresh = await safeRefresh()
  if (simple.value && okRefresh) switchPage('home')
  if (copyWechat && res.bill_id) {
    try {
      const text = await api.getWechatText(res.bill_id)
      await api.copyToClipboard(text)
      showToast(
        okRefresh
          ? '已生成账单并复制微信通知文案，直接粘贴发租客即可！'
          : '账单已保存并复制通知文案，但刷新列表失败'
      )
    } catch {
      showToast('账单已保存，但复制微信通知失败')
    }
  } else {
    showToast(okRefresh ? '已保存账单' : '账单已保存，但刷新列表失败，请稍后刷新')
  }
}

async function onReceiptSaved() {
  postponing.value = false
  receiptBill.value = null
  showToast(await safeRefresh() ? '已更新收款单' : '已保存，但刷新列表失败')
}

async function handleEditBill(billId: number, payload: Record<string, unknown>) {
  try {
    await api.updateBillInfo(billId, payload)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '补录水电失败')
    return
  }
  const okRefresh = await safeRefresh()
  showToast(okRefresh ? '已更新账单水电与合计金额' : '已保存补录，但刷新列表失败')
}

async function handleBatchBilling(month: string) {
  if (batchBusy.value) return
  batchBusy.value = true
  try {
    const res = await api.batchCreateBills(month)
    const okRefresh = await safeRefresh()
    const skippedList = res.skipped || []
    const realErrors = skippedList.filter((item) => item.reason && item.reason !== '本月已有账单')
    if (res.created_count === 0) {
      if (realErrors.length > 0) {
        const detail = realErrors
          .slice(0, 2)
          .map((e) => `${e.room_no}室：${e.reason}`)
          .join('；')
        showToast(`未生成新账单，${realErrors.length} 户异常：${detail}`)
      } else {
        showToast('本月所有在租房间都已经出过账单了，已自动跳过重复出账！')
      }
    } else if (realErrors.length > 0) {
      showToast(
        `已批量生成 ${res.created_count} 户账单；另有 ${realErrors.length} 户失败（如 ${realErrors[0].room_no}室：${realErrors[0].reason}）`
      )
    } else {
      showToast(
        okRefresh
          ? `已一键批量生成 ${res.created_count} 户本月账单，重复房间已自动跳过！`
          : `已批量生成 ${res.created_count} 户账单，但刷新列表失败`
      )
    }
  } catch (err) {
    showToast(err instanceof Error ? err.message : '批量出账失败')
  } finally {
    batchBusy.value = false
  }
}

async function handleExportExcel(month: string) {
  try {
    const res = await api.exportBillsExcel(month)
    api.openPath(res.path, true).catch(() => {})
    showToast(`已导出账单表格并打开目录：${res.filename}`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '导出失败')
  }
}

async function handlePrintBill(billId: number) {
  try {
    const res = await api.exportBillPrint(billId)
    await api.openPath(res.path, false)
    showToast(`已生成打印收据并打开：${res.filename}`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '生成打印收据失败')
  }
}

function handleDeleteBill(bill: BillItem) {
  askConfirm({
    title: `删除未收账单 · ${bill.room_no} 室`,
    message: `确定删除 ${bill.room_no} 室 ${bill.bill_month} 账单（应收 ${formatMoney(bill.total_amount)}）吗？删除后不可恢复。`,
    confirmText: '确认删除账单',
    danger: true,
    onConfirm: async () => {
      try {
        await api.deleteBill(bill.id)
        await refreshAll()
        showToast('已删除该笔未收账单')
      } catch (err) {
        showToast(err instanceof Error ? err.message : '删除账单失败')
      }
    },
  })
}

async function handleBillingMonthChange(month: string) {
  selectedBillingMonth.value = month
  try {
    billingContext.value = await api.getBillingContext(month)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '切换月份失败')
  }
}

async function handleLedgerYearChange(year: number) {
  selectedLedgerYear.value = year
  try {
    ledger.value = await api.getLedger(year)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '切换年份失败')
  }
}

async function handleSaveRoom(payload: Record<string, unknown>, editRoomId?: number) {
  try {
    if (editRoomId) {
      await api.updateRoomInfo(editRoomId, payload)
      showAddRoom.value = false
      editRoomTarget.value = null
      await refreshAll()
      showToast(`已更新 ${payload.room_no} 室信息`)
    } else {
      await api.createRoom(payload)
      showAddRoom.value = false
      await refreshAll()
      showToast(`已新增 ${payload.room_no} 室`)
    }
  } catch (err) {
    showToast(err instanceof Error ? err.message : '保存房间失败')
  }
}

function handleDeleteRoom(room: RoomItem) {
  askConfirm({
    title: `删除空房 · ${room.room_no} 室`,
    message: `确定要删除 ${room.room_no} 室吗？该房间目前没有历史账单或抄表记录。`,
    confirmText: '确认删除房间',
    danger: true,
    onConfirm: async () => {
      try {
        await api.deleteRoom(room.id)
        drawerRoom.value = null
        await refreshAll()
        showToast(`已删除 ${room.room_no} 室`)
      } catch (err) {
        showToast(err instanceof Error ? err.message : '删除房间失败')
      }
    },
  })
}

async function handleMoveIn(roomId: number, payload: Record<string, unknown>) {
  try {
    await api.moveInTenant(roomId, payload)
    moveInRoomTarget.value = null
    drawerRoom.value = null
    await refreshAll()
    showToast(`已为新租客「${payload.tenant_name}」办理入住，初始水电底数已锁定！`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '办理入住失败')
  }
}

async function handleRenew(payload: { roomId: number; months: number }) {
  try {
    const res = await api.renewRoom(payload.roomId, payload.months)
    renewRoomTarget.value = null
    drawerRoom.value = null
    await refreshAll()
    showToast(`续签成功！新合同到期日：${res.end_date}`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '续签失败')
  }
}

async function handleCheckout(payload: {
  roomId: number
  checkoutDate: string
  water: number | null
  hotWater: number | null
  electric: number | null
  deductionAmount: number
  deductionNote: string
}) {
  try {
    await api.checkoutRoom(payload.roomId, {
      checkout_date: payload.checkoutDate,
      water: payload.water,
      hot_water: payload.hotWater,
      electric: payload.electric,
      deduction_amount: payload.deductionAmount,
      deduction_note: payload.deductionNote,
    })
    checkoutRoomTarget.value = null
    drawerRoom.value = null
    await refreshAll()
    showToast('已办妥退租并置为空置，历史账单已完整保留！')
  } catch (err) {
    showToast(err instanceof Error ? err.message : '退租结算失败')
  }
}

async function handleAddExpense(payload: {
  expense_date: string
  amount: number
  category: string
  note: string
}) {
  try {
    await api.addExpense(payload)
    showAddExpense.value = false
    await refreshAll()
    showToast(`已记一笔支出：${payload.note} ${formatMoney(payload.amount)}`)
  } catch (err) {
    showToast(err instanceof Error ? err.message : '保存支出失败')
  }
}

function handleDeleteExpense(expenseId: number) {
  askConfirm({
    title: '删除支出记录',
    message: '确定要删除这笔房东支出记录吗？删除后将自动重新计算净到手金额。',
    confirmText: '确认删除',
    danger: true,
    onConfirm: async () => {
      try {
        await api.deleteExpense(expenseId)
        await refreshAll()
        showToast('已删除该笔支出记录')
      } catch (err) {
        showToast(err instanceof Error ? err.message : '删除失败')
      }
    },
  })
}

async function openBackupModal() {
  try {
    backupInfo.value = await api.getBackupInfo()
    showBackup.value = true
  } catch (err) {
    showToast(err instanceof Error ? err.message : '读取备份信息失败')
  }
}

async function handleExportBackup() {
  try {
    const res = await api.exportBackup()
    if (!res.cancelled) {
      backupInfo.value = await api.getBackupInfo()
      showToast(`备份已保存：${res.path}`)
    }
  } catch (err) {
    showToast(err instanceof Error ? err.message : '导出备份失败')
  }
}

function handleRestoreBackup(path?: string) {
  askConfirm({
    title: '确认从备份恢复数据',
    message:
      '恢复备份会用备份文件覆盖当前数据库（恢复前系统会自动保留一份当前数据快照）。确定要继续吗？',
    confirmText: '确认恢复数据',
    danger: true,
    onConfirm: async () => {
      try {
        const res = await api.restoreBackup(path)
        if (!res.cancelled) {
          showBackup.value = false
          await refreshAll()
          showToast('已从备份恢复数据！')
        }
      } catch (err) {
        showToast(err instanceof Error ? err.message : '恢复备份失败')
      }
    },
  })
}

async function handleUploadReceiptImage(kind: 'stamp' | 'signature') {
  try {
    const res = await api.uploadReceiptImage(kind)
    if (!res.cancelled) {
      receiptPrefs.value = await api.getReceiptPrefs()
      showToast(kind === 'signature' ? '已更新电子签名图片' : '已更新个人收款印章')
    }
  } catch (err) {
    showToast(err instanceof Error ? err.message : '上传图片失败')
  }
}

async function handleSaveSignature(dataUri: string) {
  try {
    await api.saveSignatureDataUri(dataUri)
    receiptPrefs.value = await api.getReceiptPrefs()
    showSignPad.value = false
    showToast(dataUri ? '电子签名已保存，所有收款单将自动生效！' : '已清除手写电子签名')
  } catch (err) {
    showToast(err instanceof Error ? err.message : '保存电子签名失败')
  }
}

async function handleSavePayee(name: string) {
  try {
    await api.savePayeeName(name)
    receiptPrefs.value = await api.getReceiptPrefs()
    showToast('收款人名称已更新')
  } catch (err) {
    showToast(err instanceof Error ? err.message : '保存失败')
  }
}
</script>

<template>
  <div class="app">
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-mark">
          <img :src="'./assets/v4/logo.png'" alt="租房管家" />
        </div>
        <div>
          <div class="brand-name">租房管家</div>
          <div class="brand-sub">{{ simple ? '简洁模式' : '完整模式' }}</div>
        </div>
      </div>

      <nav class="nav" aria-label="主导航">
        <button
          type="button"
          class="nav-item"
          :class="{ active: currentPage === 'home' }"
          @click="switchPage('home')"
        >
          <span class="nav-left"><AppIcon name="clipboard" /> {{ simple ? '收租本' : '今日待办' }}</span>
          <span v-if="!simple && dashboard.todo_total > 0" class="nav-badge">{{ dashboard.todo_total }}</span>
        </button>

        <button
          type="button"
          class="nav-item"
          :class="{ active: currentPage === 'rooms' }"
          @click="switchPage('rooms')"
        >
          <span class="nav-left"><AppIcon name="door" />全部房间</span>
        </button>

        <button
          type="button"
          class="nav-item"
          :class="{ active: currentPage === 'billing' }"
          @click="switchPage('billing')"
        >
          <span class="nav-left"><AppIcon name="receipt" />{{ simple ? '算房租水电' : '抄表出账' }}</span>
        </button>

        <button
          type="button"
          class="nav-item"
          :class="{ active: currentPage === 'ledger' }"
          @click="switchPage('ledger')"
        >
          <span class="nav-left"><AppIcon name="wallet" />收支账本</span>
        </button>
      </nav>

      <div class="side-foot">
        <button class="btn" @click="simple = !simple; switchPage('home')">{{ simple ? '切换到完整模式' : '回到简洁模式' }}</button>
        <div>
          <div class="seg-label">
            <span>字体大小</span>
            <span>{{ fontLabel }}</span>
          </div>
          <div class="seg" role="group" aria-label="字体大小">
            <button type="button" :class="{ active: fontSize === 'std' }" @click="applyFont('std')">标准</button>
            <button type="button" :class="{ active: fontSize === 'lg' }" @click="applyFont('lg')">大字</button>
            <button type="button" :class="{ active: fontSize === 'xl' }" @click="applyFont('xl')">特大</button>
          </div>
        </div>

        <div class="safe-pill" title="每次更新或关闭都会自动备份，防误删防崩溃">
          <AppIcon name="shield" /><span>数据自动备份保护中</span>
        </div>
      </div>
    </aside>

    <div class="main">
      <header class="topbar">
        <div>
          <h1 class="topbar-title">{{ pageMeta[0] }}</h1>
          <div class="topbar-sub">{{ pageMeta[1] }}</div>
        </div>
        <div class="topbar-actions">
          <button v-if="currentPage === 'home'" class="btn btn-soft" @click="phoneOpen = true">
            <AppIcon name="message" />{{ phoneLabel }}
          </button>
          <button v-if="!simple" type="button" class="btn btn-soft" @click="openBackupModal">
            <AppIcon name="cloud" />备份与恢复
          </button>
          <button v-if="!simple" type="button" class="btn btn-primary btn-lg" @click="switchPage('billing')">
            <AppIcon name="plus" />快速抄表出账
          </button>
        </div>
      </header>

      <main class="content">
        <div v-if="loadError" class="note note--amber" style="margin-bottom: var(--s-5)">
          <AppIcon name="alert" />
          <span>{{ loadError }}</span>
        </div>

        <template v-if="currentPage === 'home' && simple">
          <RentBook v-if="loaded" :dashboard="dashboard" :rooms="rooms"
            @collect="collectBill = $event" @later="postponing = true; receiptBill = $event"
            @receipt="receiptBill = $event" @room="openRoomDrawer" @add="showAddRoom = true"
            @bill="goBillingWithRoom" @copy="handleCopyWechat" />
          <p v-else-if="!loadError">正在读取账本…</p>
        </template>
        <HomeView
          v-else-if="currentPage === 'home'"
          :dashboard="dashboard"
          @switch-page="switchPage"
          @open-collect="(b) => (collectBill = b)"
          @copy-wechat="handleCopyWechat"
          @go-billing="goBillingWithRoom"
          @open-renew="(r) => (renewRoomTarget = r)"
        />

        <RoomsView
          v-else-if="currentPage === 'rooms'"
          :rooms="rooms"
          @open-room="openRoomDrawer"
          @open-add-room="showAddRoom = true"
        />

        <BillingView
          :simple="simple"
          v-else-if="currentPage === 'billing'"
          :occupied-rooms="billingContext.occupied_rooms"
          :recent-bills="billingContext.recent_bills"
          :receipt-prefs="receiptPrefs"
          :initial-room-no="billingTargetRoomNo"
          :current-month="billingContext.bill_month"
          :batch-busy="batchBusy"
          @create-bill="handleCreateBill"
          @batch-billing="handleBatchBilling"
          @month-change="handleBillingMonthChange"
          @open-collect="(b) => (collectBill = b)"
          @view-receipt="(b) => (receiptBill = b)"
          @open-sign-pad="showSignPad = true"
          @undo-payment="handleUndoPayment"
          @delete-bill="handleDeleteBill"
          @edit-bill="handleEditBill"
          @print-bill="handlePrintBill"
          @copy-wechat="handleCopyWechat"
          @export-excel="handleExportExcel"
        />

        <LedgerView
          v-else-if="currentPage === 'ledger'"
          :ledger="ledger"
          @open-add-expense="showAddExpense = true"
          @delete-expense="handleDeleteExpense"
          @year-change="handleLedgerYearChange"
        />
      </main>
    </div>

    <!-- 弹窗与抽屉 -->
    <PhoneSettings :open="phoneOpen" @close="phoneOpen = false; refreshPhone()" @changed="refreshPhone" />
    <CollectModal
      :simple="simple"
      :open="Boolean(collectBill)"
      :bill="collectBill"
      :busy="collectBusy"
      @close="collectBill = null"
      @submit="handleCollectSubmit"
    />

    <RoomDrawer
      :open="Boolean(drawerRoom)"
      :room="drawerRoom"
      :bills="drawerBills"
      :history-counts="drawerHistoryCounts"
      @close="drawerRoom = null"
      @open-collect="(b) => { drawerRoom = null; collectBill = b }"
      @view-receipt="(b) => { drawerRoom = null; receiptBill = b }"
      @go-billing="(no) => { drawerRoom = null; goBillingWithRoom(no) }"
      @open-renew="(r) => { drawerRoom = null; renewRoomTarget = r }"
      @open-checkout="(r) => { drawerRoom = null; checkoutRoomTarget = r }"
      @open-move-in="(r) => { drawerRoom = null; moveInRoomTarget = r }"
      @open-edit="(r) => { drawerRoom = null; editRoomTarget = r; showAddRoom = true }"
      @delete-room="handleDeleteRoom"
    />

    <RenewModal
      :open="Boolean(renewRoomTarget)"
      :room="renewRoomTarget"
      @close="renewRoomTarget = null"
      @submit="handleRenew"
    />

    <CheckoutModal
      :open="Boolean(checkoutRoomTarget)"
      :room="checkoutRoomTarget"
      @close="checkoutRoomTarget = null"
      @submit="handleCheckout"
    />

    <AddRoomModal
      :simple="simple"
      :open="showAddRoom"
      :edit-room="editRoomTarget"
      @close="showAddRoom = false; editRoomTarget = null"
      @submit="handleSaveRoom"
    />

    <MoveInModal
      :open="Boolean(moveInRoomTarget)"
      :room="moveInRoomTarget"
      @close="moveInRoomTarget = null"
      @submit="handleMoveIn"
    />

    <ExpenseModal :open="showAddExpense" @close="showAddExpense = false" @submit="handleAddExpense" />

    <BackupModal
      :open="showBackup"
      :backup-info="backupInfo"
      :payee-name="receiptPrefs.payee_name"
      @close="showBackup = false"
      @export-backup="handleExportBackup"
      @restore-backup="handleRestoreBackup"
      @save-payee="handleSavePayee"
      @open-sign-pad="showBackup = false; showSignPad = true"
      @upload-image="handleUploadReceiptImage"
    />

    <ReceiptModal
      :postponing="postponing"
      :open="Boolean(receiptBill)"
      :bill="receiptBill"
      :receipt-prefs="receiptPrefs"
      @close="receiptBill = null; postponing = false"
      @saved="onReceiptSaved"
      @print-bill="handlePrintBill"
      @copy-wechat="handleCopyWechat"
      @open-sign-pad="showSignPad = true"
    />

    <SignaturePadModal
      :open="showSignPad"
      :current-signature="receiptPrefs.signature_data_uri"
      @close="showSignPad = false"
      @save="handleSaveSignature"
      @clear-saved="handleSaveSignature('')"
    />

    <ConfirmModal
      :open="confirmState.open"
      :title="confirmState.title"
      :message="confirmState.message"
      :confirm-text="confirmState.confirmText"
      :danger="confirmState.danger"
      @close="confirmState.open = false"
      @confirm="runConfirm"
    />

    <!-- 底部提示条（支持撤回） -->
    <div class="toast" :class="{ show: toastVisible }" role="status" aria-live="polite">
      <span>{{ toastMsg }}</span>
      <button v-if="lastUndoFn" type="button" class="toast-undo" @click="runUndo">撤回刚才操作</button>
    </div>
  </div>
</template>
