import type {
  ApiResult,
  BackupInfo,
  BillItem,
  CheckoutPreview,
  DashboardData,
  LedgerData,
  ReceiptPrefs,
  RoomItem,
} from '../types/models'

type PyWebViewApi = Record<string, (...args: unknown[]) => Promise<ApiResult<unknown>>>

declare global {
  interface Window {
    pywebview?: {
      api?: PyWebViewApi
    }
  }
}

function getNativeApi(): PyWebViewApi | null {
  const api = window.pywebview?.api
  // pywebview 会先挂一个空的 api 对象，方法随后才注入；空对象不算就绪
  if (!api || Object.keys(api).length === 0) return null
  return api
}

// WebView2 冷启动首次注入桥接常常超过 3 秒，等太短会误判成「未就绪」
const READY_TIMEOUT_MS = 15000

export async function waitForPywebview(timeoutMs = READY_TIMEOUT_MS): Promise<boolean> {
  if (getNativeApi()) return true
  return new Promise((resolve) => {
    const start = Date.now()
    const onReady = () => {
      window.removeEventListener('pywebviewready', onReady)
      resolve(true)
    }
    window.addEventListener('pywebviewready', onReady)
    const timer = window.setInterval(() => {
      if (getNativeApi()) {
        window.clearInterval(timer)
        window.removeEventListener('pywebviewready', onReady)
        resolve(true)
      } else if (Date.now() - start > timeoutMs) {
        window.clearInterval(timer)
        window.removeEventListener('pywebviewready', onReady)
        resolve(false)
      }
    }, 50)
  })
}

async function callApi<T>(method: string, ...args: unknown[]): Promise<T> {
  let native = getNativeApi()
  if (!native || typeof native[method] !== 'function') {
    // 首屏可能早于桥接注入，这里按「方法可用」为准再等一次
    const deadline = Date.now() + READY_TIMEOUT_MS
    while (Date.now() < deadline) {
      native = getNativeApi()
      if (native && typeof native[method] === 'function') break
      await new Promise((resolve) => window.setTimeout(resolve, 50))
    }
    native = getNativeApi()
  }
  if (!native || typeof native[method] !== 'function') {
    throw new Error(`桌面服务未就绪（${method}），请在租房管家桌面端中运行`)
  }
  const res = (await native[method](...args)) as ApiResult<T>
  if (!res || !res.ok) {
    throw new Error(res?.error || '操作失败')
  }
  return res.data as T
}

export interface RentQuote {
  start: string
  end: string
  full_months: number
  extra_days: number
  rent_amount: number
}

export interface PhoneConfig {
  enabled: boolean
  sender_email: string
  receiver_email: string
  has_code: boolean
  send_time: string
  pay_days: number
  contract_days: number
  skip_if_empty: boolean
}
export interface PhoneState {
  last_sent_date: string
  last_attempt_time: string
  last_result: string
}

export const api = {
  phoneStatus: () => callApi<PhoneState & Pick<PhoneConfig, 'enabled' | 'send_time'>>('phone_status'),
  phoneSettings: () => callApi<{config: PhoneConfig; state: PhoneState; preview: string}>('phone_settings'),
  phoneAction: (action: string, payload: Record<string, unknown>) => callApi<string>('phone_action', action, payload),
  previewRentPeriod: (room: number, month: string, start: string, end: string) =>
    callApi<RentQuote>('preview_rent_period', room, month, start, end),
  getDashboard: (month?: string) => callApi<DashboardData>('get_dashboard', month ?? null),
  listRooms: (month?: string) => callApi<RoomItem[]>('list_rooms', month ?? null),
  getRoomDetail: (roomId: number) =>
    callApi<{ room: RoomItem; bills: BillItem[]; meters: unknown[]; history_counts: Record<string, number> }>(
      'get_room_detail',
      roomId
    ),
  createRoom: (payload: Record<string, unknown>) => callApi<RoomItem>('create_room', payload),
  updateRoomInfo: (roomId: number, payload: Record<string, unknown>) =>
    callApi<RoomItem>('update_room_info', roomId, payload),
  deleteRoom: (roomId: number) => callApi<boolean>('delete_room', roomId),
  moveInTenant: (roomId: number, payload: Record<string, unknown>) =>
    callApi<Record<string, unknown>>('move_in_tenant', roomId, payload),
  renewRoom: (roomId: number, months: number) =>
    callApi<{ room_id: number; old_end_date: string; end_date: string; months: number }>(
      'renew_room',
      roomId,
      months
    ),
  previewCheckout: (roomId: number, payload: Record<string, unknown>) =>
    callApi<CheckoutPreview>('preview_checkout', roomId, payload),
  checkoutRoom: (roomId: number, payload: Record<string, unknown>) =>
    callApi<Record<string, unknown>>('checkout_room', roomId, payload),
  getBillingContext: (billMonth?: string) =>
    callApi<{ bill_month: string; occupied_rooms: RoomItem[]; recent_bills: BillItem[] }>(
      'get_billing_context',
      billMonth ?? null
    ),
  createBill: (payload: Record<string, unknown>) =>
    callApi<{ bill_id: number; reading_id: number; bill: BillItem }>('create_bill', payload),
  batchCreateBills: (billMonth?: string) =>
    callApi<{
      created_count: number
      skipped_count: number
      created_bill_ids: number[]
      done?: Array<{ room_no: string; bill_id: number; total: number }>
      skipped?: Array<{ room_no: string; reason: string }>
    }>('batch_create_bills', billMonth ?? null),
  updateBillInfo: (billId: number, payload: Record<string, unknown>) =>
    callApi<BillItem>('update_bill_info', billId, payload),
  getWechatText: (billId: number) => callApi<string>('get_wechat_text', billId),
  copyToClipboard: (text: string) => callApi<boolean>('copy_to_clipboard', text),
  deleteBill: (billId: number) => callApi<boolean>('delete_bill', billId),
  exportBillsExcel: (billMonth?: string) =>
    callApi<{ path: string; filename: string }>('export_bills_excel', billMonth ?? null),
  exportBillPrint: (billId: number) =>
    callApi<{ path: string; filename: string }>('export_bill_print', billId),
  openPath: (path: string, reveal = false) => callApi<boolean>('open_path', path, reveal),
  recordPayment: (
    billId: number,
    amount: number,
    waiveAmount: number,
    advanceNextPay: boolean,
    paymentMethod = '微信'
  ) =>
    callApi<{ bill: BillItem; settled: boolean; undo_token: string; advanced_next_pay_date: string }>(
      'record_payment',
      billId,
      amount,
      waiveAmount,
      advanceNextPay,
      paymentMethod
    ),
  undoLastCollection: (token: string) => callApi<boolean>('undo_last_collection', token),
  undoBillPayment: (billId: number) =>
    callApi<{ undone: boolean; bill: BillItem }>('undo_bill_payment', billId),
  getLedger: (year?: number, month?: string) =>
    callApi<LedgerData>('get_ledger', year ?? null, month ?? null),
  addExpense: (payload: Record<string, unknown>) => callApi<{ id: number }>('add_expense', payload),
  deleteExpense: (expenseId: number) => callApi<boolean>('delete_expense', expenseId),
  getBackupInfo: () => callApi<BackupInfo>('get_backup_info'),
  exportBackup: (destPath?: string) =>
    callApi<{ cancelled: boolean; path: string }>('export_backup', destPath ?? null),
  restoreBackup: (backupPath?: string) =>
    callApi<{ cancelled: boolean; path: string }>('restore_backup', backupPath ?? null),
  getReceiptPrefs: () => callApi<ReceiptPrefs>('get_receipt_prefs'),
  savePayeeName: (name: string) => callApi<string>('save_payee_name', name),
  saveSignatureDataUri: (dataUri: string) =>
    callApi<{ cleared: boolean; path: string }>('save_signature_data_uri', dataUri),
  uploadReceiptImage: (kind: 'qr' | 'stamp' | 'signature', sourcePath?: string) =>
    callApi<{ cancelled: boolean; path: string }>('upload_receipt_image', kind, sourcePath ?? null),
  getUiPrefs: () => callApi<{ font_size: 'std' | 'lg' | 'xl' }>('get_ui_prefs'),
  saveUiPrefs: (prefs: { font_size: 'std' | 'lg' | 'xl' }) =>
    callApi<{ font_size: string }>('save_ui_prefs', prefs),
}
