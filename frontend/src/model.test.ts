import { describe, expect, test } from 'vitest'
import { adjust, example, forecast, money, pathCount, validPlan } from './model'

test('B13 rounding across ten thousand eok promotes the amount to jo', () => {
  expect(money(99_999_999)).toBe('1조')
  expect(money(99_999_949)).toBe('9,999.99억')
  expect(money(100_000_000)).toBe('1조')
})

const flat = {
  ...example, age: 59, retirement: 60, end: 61, assets: 100, saving: 10, spending: 10,
  growth: 0, retiredGrowth: 0, volatility: 0, inflation: 0, pension: 0,
}

describe('retirement cash flows', () => {
  test('12 contributions, then 12 withdrawals, with no market risk', () => {
    const result = forecast(flat)
    expect(result.points[1]).toEqual({ age: 60, p10: 220, p25: 220, median: 220, p75: 220, p90: 220 })
    expect(result.points[2].median).toBe(100)
    expect(result.budget).toBe(18)
    expect(result.successes).toBe(pathCount)
    expect(result.depletionAge).toBeNull()
  })
  test('a zero balance on the last payment counts as funded', () => {
    const exact = { ...flat, assets: 0 }
    expect(forecast(exact).successes).toBe(pathCount)
    expect(forecast({ ...exact, spending: 11 }).successes).toBe(0)
  })
  test('pension cannot repair an earlier shortfall and starts only at the chosen age', () => {
    const p = { ...flat, assets: 0, saving: 0, pension: 30, pensionAge: 61, end: 62 }
    const result = forecast(p)
    expect(result.successes).toBe(0)
    expect(result.points.at(-1)?.median).toBe(0)
    expect(result.budget).toBe(0)
    expect(result.depletionAge).toBeCloseTo(60 + 1 / 12)
    expect(forecast({ ...p, pensionAge: 60 }).budget).toBe(30)
    expect(forecast({ ...p, pensionAge: 45 }).points[1].median).toBe(0)
  })
  test('matching nominal return and inflation preserves purchasing power', () => {
    const p = { ...flat, growth: 3, inflation: 3, retiredGrowth: 3 }
    expect(forecast(p)).toEqual(forecast(flat))
    expect(adjust(p, 'nominal', 61)).toBeCloseTo(1.03 ** 2)
    expect(adjust(p, 'real', 61)).toBe(1)
  })
  test('reproducible, ordered intervals and a 90% budget on the same paths', () => {
    const p = { ...example, age: 55, end: 70 }
    const result = forecast(p)
    expect(forecast(p)).toEqual(result)
    for (const point of result.points) {
      const series = [point.p10, point.p25, point.median, point.p75, point.p90]
      expect(series).toEqual([...series].sort((a, b) => a - b))
    }
    expect(forecast({ ...p, spending: result.budget }).successes).toBeGreaterThanOrEqual(pathCount * .9)
    expect(forecast({ ...p, spending: result.budget + 1 }).successes).toBeLessThan(pathCount * .9)
  })
  test('invalid and non-finite plans are rejected', () => {
    for (const values of [{ assets: NaN }, { volatility: -1 }, { retirement: 35 }, { end: 60 },
      { spending: 0 }, { saving: 0.1 }, { growth: 3.44 }, { age: '45' }, { owner: 'other' }]) {
      expect(validPlan({ ...example, ...values })).toBe(false)
    }
  })
})

test('retirement volatility override is optional for legacy plans and rejects non-finite investments', () => {
  expect(validPlan(example)).toBe(true)
  expect(validPlan({ ...example, retiredVolatility: 15 })).toBe(true)
  expect(validPlan({ ...example, retiredVolatility: NaN })).toBe(false)
  const retirement = { ...example, age: 59, retirement: 60, end: 65, volatility: 0 }
  expect(forecast({ ...retirement, retiredVolatility: 20 }).points.at(-1)?.p10).not.toEqual(forecast(retirement).points.at(-1)?.p10)
  for (const investment of [{ initialKrw: NaN, growth: 5, volatility: 20 }, { initialKrw: 100, growth: Infinity, volatility: 20 }, { initialKrw: 100, growth: 5, volatility: NaN }]) expect(() => forecast(example, investment)).toThrow('유한')
})
