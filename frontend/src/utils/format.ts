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
  elecSwapped: boolean
  oldElecFinal: number
  newElecStart: number
}) {
  const coldUse = Math.max(0, +(params.currCold - params.prevCold).toFixed(1))
  const hotUse = Math.max(0, +(params.currHot - params.prevHot).toFixed(1))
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
