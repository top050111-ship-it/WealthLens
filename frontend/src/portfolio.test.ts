import { expect, test } from 'vitest'
import { adjust, example, expectedAccumulation, forecast } from './model'
import { emptyPortfolio, investmentFor, samplePortfolio, validPortfolio, validSavedPortfolio } from './portfolio'

const holding = { symbol: 'SYNTH', name: '', valueKrw: 50_000, growth: 8, volatility: 20 }
const pair = { ...emptyPortfolio, holdings: [holding, { ...holding, symbol: 'SYNTH-B', growth: 4 }] }

test('weighted return and risk include uncorrelated cash and common stock correlation', () => {
  expect(investmentFor(emptyPortfolio)).toBeUndefined()
  expect(investmentFor({ ...emptyPortfolio, cashKrw: 500 })).toEqual({ initialKrw: 500, growth: 2, volatility: 0 })
  expect(investmentFor({ ...pair, correlation: 100 })).toEqual({ initialKrw: 100000, growth: 6, volatility: 20 })
  expect(investmentFor({ ...pair, correlation: 0 })!.volatility).toBeCloseTo(Math.sqrt(200))
  expect(investmentFor(pair)!.volatility).toBeCloseTo(Math.sqrt(300))
  const mixed = investmentFor({ ...pair, cashKrw: 100000 })!
  expect(mixed.growth).toBe(4)
  expect(mixed.volatility).toBeCloseTo(Math.sqrt(300) / 2)
})

test('real expected assets reconcile with the closed form, then convert to future won', () => {
  const p = { ...example, saving: 5 }
  const investment = { initialKrw: 1_000_003, growth: 7, volatility: 17 }
  const factor = (1.07 / 1.02) ** (1 / 12)
  const future = expectedAccumulation(p, investment, 5)
  expect(future).toBeCloseTo(100.0003 * factor ** 60 + 5 * (factor ** 60 - 1) / (factor - 1), 8)
  expect(expectedAccumulation({ ...p, saving: 0 }, investment, 5) *
    adjust(p, 'nominal', p.age + 5)).toBeCloseTo(100.0003 * 1.07 ** 5)
  expect(() => expectedAccumulation(p, investment, 26)).toThrow()
})

test('replacement keeps won precision and uses the retirement rate only after the last deposit', () => {
  const p = { ...example, age: 59, end: 61, saving: 2, inflation: 0, retiredGrowth: 10, pension: 3, pensionAge: 60, spending: 3 }
  const investment = { initialKrw: 1_000_003, growth: 0, volatility: 0 }
  const { points } = forecast(p, investment)
  expect(points[0].median).toBe(100.0003)
  expect(points[1].p10).toBeCloseTo(124.0003)
  expect(points[1].p90).toBe(expectedAccumulation(p, investment, 1))
  expect(points[2].median).toBeCloseTo(124.0003 * 1.1)
})

test('one year simulated lognormal percentiles agree with theoretical bands', () => {
  const p = { ...example, age: 59, end: 61, saving: 0, inflation: 0 }
  const investment = { initialKrw: 1_000_000, growth: 6, volatility: 20 }
  const { points } = forecast(p, investment)
  const expected = expectedAccumulation(p, investment, 1)
  expect(expected).toBeCloseTo(106)
  for (const [actual, z] of [[points[1].p10, -1.28155], [points[1].median, 0], [points[1].p90, 1.28155]]) {
    expect(Math.abs(actual / (expected * Math.exp(-0.02 + 0.2 * z)) - 1)).toBeLessThan(.04)
  }
})

test('invalid or extra fields cannot enter the vault', () => {
  expect(validPortfolio(samplePortfolio)).toBe(true)
  for (const overrides of [
    { correlation: -0.1 }, { cashGrowth: 30.1 }, { cashKrw: 100_000_000_000 },
    { holdings: [holding, holding] }, { holdings: [{ ...holding, growth: 5.08 }] },
    { holdings: [{ ...holding, quantity: '1' }] }, { holdings: [{ ...holding, volatility: NaN }] },
    { holdings: [{ ...holding, name: '\u0000' }] }, { source: { holdingsAt: '' } },
  ]) expect(validPortfolio({ ...pair, ...overrides })).toBe(false)
  expect(validSavedPortfolio({ portfolio: emptyPortfolio, linked: true })).toBe(false)
})
