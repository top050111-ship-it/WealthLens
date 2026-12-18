import { expect, test } from 'vitest'
import manual from '../fixtures/synthetic-manual.json'
import { importEquityLens } from './equityLens'
import { totalKrw } from './portfolio'

const time = '2026-01-15T13:00:00.123456+09:00'
const now = Date.parse('2026-01-15T05:00:00Z')
const row = { symbol: 'synth-a', currency: 'USD', quantity: '12.5', price: '80', value_krw: '1400000',
  name: '가상 A', price_at: time, weight_pct: 2, average_price: 'discard-me' }
const snapshot = {
  as_of: time, valuation_at: time, calculated_equity_value_krw: '1400000',
  holdings_source: 'demo', fx: { midRate: '1400', validFrom: time }, positions: [row],
}
const parse = (value: unknown) => importEquityLens(JSON.stringify(value), now)

test('native manual v2 verifies a Python-generated checksum before converting KRW and USD', async () => {
  const result = await parse(manual)
  expect(result.holdings.map(p => p.valueKrw)).toEqual([1400000, 600000])
  expect(totalKrw(result)).toBe(2000000)
  await expect(parse({ ...manual, snapshot: { ...manual.snapshot, fx: null } })).rejects.toThrow('체크섬')
  await expect(parse({ ...manual, version: 1 })).rejects.toThrow()
})

test('valued snapshot retains only normalized fields and source times', async () => {
  const portfolio = await importEquityLens('\uFEFF' + JSON.stringify(snapshot), now)
  expect(portfolio.holdings).toEqual([{ symbol: 'SYNTH-A', name: '가상 A', valueKrw: 1400000, growth: 6, volatility: 20 }])
  expect(portfolio.source).toMatchObject({ holdingsAt: '2026-01-15T04:00:00.123Z', demo: true, hasWarnings: false })
  expect(JSON.stringify(portfolio)).not.toContain('discard-me')
  const cached = await parse({ ...snapshot, fx: undefined, holdings_source: 'cached',
    positions: [{ ...row, value_krw: undefined, val_krw: row.value_krw }] })
  expect(cached.source).toMatchObject({ hasWarnings: true, observedAt: null })
})

test('malformed, inconsistent, oversized or ambiguous imports fail as a unit', async () => {
  await expect(importEquityLens('{')).rejects.toThrow('JSON')
  for (const bad of [
    { as_of: '2026-02-31T00:00:00Z' }, { as_of: '2026-01-15T19:00:00Z' }, { as_of: null },
    { positions: [] }, { positions: Array(101).fill(row) }, { fx: { midRate: 'oops' } },
    { calculated_equity_value_krw: '20' }, { positions: [row, { ...row, symbol: 'SYNTH-A' }] },
    { positions: [row, { ...row, symbol: 'TEST', price: '-20' }] },
  ]) await expect(parse({ ...snapshot, ...bad })).rejects.toThrow()
  for (const bad of [
    { currency: 'EUR' }, { quantity: -1 }, { price: null }, { quantity: 0 },
    { value_krw: 'NaN' }, { value_krw: 999 }, { price: '1e309' }, { price: 1e308 },
    { symbol: ' ' }, { symbol: '<bad>' }, { name: 'bad\u0000name' },
  ]) await expect(parse({ ...snapshot, positions: [{ ...row, ...bad }] })).rejects.toThrow()
})
