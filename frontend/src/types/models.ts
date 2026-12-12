export interface ApiResult<T> {
  ok: boolean
  data?: T
  error?: string
}

export interface RoomItem {
  id: number
  room_no: string
  tenant_name: string
  phone: string
  monthly_rent: number
  deposit: number
  water_price: number
  electric_price: number
  hot_water_price: number
  fixed_fee: number
  start_date: string
  end_date: string
  next_pay_date: string
  status: '在租' | '空置'
  notes: string
  fixed_fee_note: string
  pay_cycle: number
  pay_cycle_months: number
  pay_cycle_label: string
  pay_day: number
  days_to_bill: number | null
  expiring_days: number | null
  unpaid: number
  billed_this_month: boolean
  cold_reading: number | null
  hot_reading: number | null
  elec_reading: number | null
  reading_date: string
}

export interface BillItem {
  id: number
  room_id: number
  room_no: string
  tenant_name: string
  tenant_display: string
  bill_month: string
  rent_amount: number
  water_usage: number
  water_fee: number
  electric_usage: number
  electric_fee: number
  hot_water_usage: number
  hot_water_fee: number
  other_fee: number
  total_amount: number
  paid_amount: number
  waive_amount: number
  outstanding: number
  due_date: string
  status: string
  paid_date: string
  payment_method: string
  overdue_days: number
  due_in_days: number | null
  prev_water_reading?: number | null
  current_water_reading?: number | null
  prev_hot_water_reading?: number | null
  current_hot_water_reading?: number | null
  prev_electric_reading?: number | null
  current_electric_reading?: number | null
  rent_start_date?: string
  rent_end_date?: string
  extra_fee_note?: string
}

export interface DashboardData {
  today: string
  today_chinese: string
  current_month: string
  kpis: {
    paid_this_month: number
    unpaid_amount: number
    unpaid_count: number
    collection_rate: number
    occupied_count: number
    vacant_count: number
    total_rooms: number
  }
  unpaid_bills: BillItem[]
  need_bill_rooms: RoomItem[]
  expiring_rooms: RoomItem[]
  todo_total: number
}

export interface ExpenseItem {
  id: number
  expense_date: string
  amount: number
  category: string
  room_id: number | null
  note: string
}

export interface LedgerData {
  year: number
  current_month: string
  month_kpis: {
    paid: number
    expenses: number
    net: number
    expense_count: number
  }
  year_summary: {
    year: number
    collected: number
    outstanding: number
    expenses: number
    net_income: number
  }
  expenses: ExpenseItem[]
  monthly_history: Array<{ month: string; label: string; value: number }>
}

export interface ReceiptPrefs {
  payee_name: string
  qr_data_uri: string
  stamp_data_uri: string
  signature_data_uri: string
}

export interface BackupInfo {
  db_path: string
  backup_dir: string
  recent_backups: Array<{ name: string; path: string; size_kb: number }>
}

export interface CheckoutPreview {
  checkout_date: string
  rent_start: string
  rent_end: string
  rent_amount: number
  rent_calc_note: string
  water_prev: number | null
  electric_prev: number | null
  hot_prev: number | null
  water_usage: number
  water_fee: number
  electric_usage: number
  electric_fee: number
  hot_water_usage: number
  hot_water_fee: number
  fixed_fee: number
  final_total: number
  create_final: boolean
  unpaid_amount: number
  deposit: number
  deduction_amount: number
  deduction_note: string
  refund_amount: number
}
