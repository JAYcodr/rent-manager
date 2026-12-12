export function localTodayIso(date: Date = new Date()): string {
  const yyyy = date.getFullYear()
  const mm = String(date.getMonth() + 1).padStart(2, '0')
  const dd = String(date.getDate()).padStart(2, '0')
  return `${yyyy}-${mm}-${dd}`
}

export function localCurrentMonth(date: Date = new Date()): string {
  const yyyy = date.getFullYear()
  const mm = String(date.getMonth() + 1).padStart(2, '0')
  return `${yyyy}-${mm}`
}

export function formatMoney(n: number | string | null | undefined): string {
  const val = Number(n ?? 0)
  return '¥ ' + val.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

export function splitMoneyParts(n: number | string | null | undefined): { intPart: string; decPart: string } {
  const val = Number(n ?? 0)
  const s = val.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  const i = s.lastIndexOf('.')
  if (i === -1) return { intPart: s, decPart: '.00' }
  return { intPart: s.slice(0, i), decPart: s.slice(i) }
}

export function addMonthsIso(isoDate: string, months: number): string {
  const base = isoDate ? new Date(`${isoDate}T00:00:00`) : new Date()
  if (Number.isNaN(base.getTime())) return ''
  const targetMonthIdx = base.getFullYear() * 12 + base.getMonth() + months
  const year = Math.floor(targetMonthIdx / 12)
  const month = targetMonthIdx % 12
  const lastDay = new Date(year, month + 1, 0).getDate()
  const day = Math.min(base.getDate(), lastDay)
  const mm = String(month + 1).padStart(2, '0')
  const dd = String(day).padStart(2, '0')
  return `${year}-${mm}-${dd}`
}

export function computeBillPreview(params: {
  rent: number
  fixed: number
  prevCold: number
  currCold: number
  coldRate: number
  prevHot: number
  currHot: number
  hotRate: number
  prevElec: number
  currElec: number
  elecRate: number
  extra: number
  coldSwapped?: boolean
  oldColdFinal?: number
  newColdStart?: number
  hotSwapped?: boolean
  oldHotFinal?: number
  newHotStart?: number
  elecSwapped: boolean
  oldElecFinal: number
  newElecStart: number
}) {
  let coldUse = Math.max(0, +(params.currCold - params.prevCold).toFixed(1))
  if (params.coldSwapped) {
    const oldPart = Math.max(0, +((params.oldColdFinal ?? params.prevCold) - params.prevCold).toFixed(1))
    const newPart = Math.max(0, +(params.currCold - (params.newColdStart ?? 0)).toFixed(1))
    coldUse = +(oldPart + newPart).toFixed(1)
  }
  let hotUse = Math.max(0, +(params.currHot - params.prevHot).toFixed(1))
  if (params.hotSwapped) {
    const oldPart = Math.max(0, +((params.oldHotFinal ?? params.prevHot) - params.prevHot).toFixed(1))
    const newPart = Math.max(0, +(params.currHot - (params.newHotStart ?? 0)).toFixed(1))
    hotUse = +(oldPart + newPart).toFixed(1)
  }
  let elecUse = Math.max(0, +(params.currElec - params.prevElec).toFixed(1))
  if (params.elecSwapped) {
    const oldPart = Math.max(0, +(params.oldElecFinal - params.prevElec).toFixed(1))
    const newPart = Math.max(0, +(params.currElec - params.newElecStart).toFixed(1))
    elecUse = +(oldPart + newPart).toFixed(1)
  }
  const coldFee = +(coldUse * params.coldRate).toFixed(2)
  const hotFee = +(hotUse * params.hotRate).toFixed(2)
  const elecFee = +(elecUse * params.elecRate).toFixed(2)
  const total = +(params.rent + params.fixed + coldFee + hotFee + elecFee + params.extra).toFixed(2)
  return { coldUse, hotUse, elecUse, coldFee, hotFee, elecFee, total }
}

export function amountToChineseUpper(amount: number | string | null | undefined): string {
  const num = Number(amount ?? 0)
  if (!Number.isFinite(num)) return '人民币零元整'
  const negative = num < 0
  const centsTotal = Math.round(Math.abs(num) * 100)
  if (centsTotal === 0) return '人民币零元整'

  const digits = ['零', '壹', '贰', '叁', '肆', '伍', '陆', '柒', '捌', '玖']
  const smallUnits = ['', '拾', '佰', '仟']
  const bigUnits = ['', '万', '亿']

  const intPart = Math.floor(centsTotal / 100)
  const jiao = Math.floor((centsTotal % 100) / 10)
  const fen = centsTotal % 10

  let intStr = ''
  if (intPart > 0) {
    let remaining = intPart
    let unitIdx = 0
    let needZero = false
    while (remaining > 0) {
      const section = remaining % 10000
      if (section === 0) {
        if (intStr && !needZero) needZero = true
      } else {
        let secStr = ''
        let secZero = false
        for (let i = 0; i < 4; i++) {
          const d = Math.floor(section / 10 ** i) % 10
          if (d === 0) {
            if (secStr && !secZero) {
              secStr = '零' + secStr
              secZero = true
            }
          } else {
            secStr = digits[d] + smallUnits[i] + secStr
            secZero = false
          }
        }
        intStr = secStr + bigUnits[unitIdx] + (needZero ? '零' : '') + intStr
        needZero = section < 1000
      }
      remaining = Math.floor(remaining / 10000)
      unitIdx++
    }
    intStr += '元'
  }

  let decStr = ''
  if (jiao === 0 && fen === 0) {
    decStr = '整'
  } else {
    if (jiao > 0) decStr += `${digits[jiao]}角`
    else if (intStr) decStr += '零'
    if (fen > 0) decStr += `${digits[fen]}分`
  }

  return `人民币${negative ? '负' : ''}${intStr}${decStr}`
}
