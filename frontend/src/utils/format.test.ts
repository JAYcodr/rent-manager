import { describe, expect, it } from 'vitest'
import { addMonthsIso, amountToChineseUpper, computeBillPreview, formatMoney, splitMoneyParts } from './format'

describe('format utilities', () => {
  it('formats money with two decimals', () => {
    expect(formatMoney(2400)).toBe('¥ 2,400.00')
    expect(splitMoneyParts(2684.5)).toEqual({ intPart: '2,684', decPart: '.50' })
  })

  it('clamps month end when adding months', () => {
    expect(addMonthsIso('2026-01-31', 1)).toBe('2026-02-28')
    expect(addMonthsIso('2026-12-28', 12)).toBe('2027-12-28')
  })

  it('computes bill preview normally and with meter swap', () => {
    const normal = computeBillPreview({
      rent: 2200,
      fixed: 50,
      prevCold: 62,
      currCold: 69,
      coldRate: 4.5,
      prevHot: 15,
      currHot: 18,
      hotRate: 22,
      prevElec: 980,
      currElec: 1160,
      elecRate: 0.85,
      extra: 0,
      elecSwapped: false,
      oldElecFinal: 0,
      newElecStart: 0,
    })
    expect(normal.coldUse).toBe(7)
    expect(normal.hotUse).toBe(3)
    expect(normal.elecUse).toBe(180)
    expect(normal.total).toBe(2500.5)

    const swapped = computeBillPreview({
      rent: 2200,
      fixed: 50,
      prevCold: 62,
      currCold: 62,
      coldRate: 4.5,
      prevHot: 15,
      currHot: 15,
      hotRate: 22,
      prevElec: 980,
      currElec: 40,
      elecRate: 0.85,
      extra: 0,
      elecSwapped: true,
      oldElecFinal: 1000,
      newElecStart: 0,
    })
    expect(swapped.elecUse).toBe(60)
    expect(swapped.elecFee).toBe(51)
  })

  it('converts amounts to Chinese uppercase RMB', () => {
    expect(amountToChineseUpper(2624)).toBe('人民币贰仟陆佰贰拾肆元整')
    expect(amountToChineseUpper(2684.5)).toBe('人民币贰仟陆佰捌拾肆元伍角')
    expect(amountToChineseUpper(0)).toBe('人民币零元整')
  })
})
