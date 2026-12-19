import { expect, test } from 'vitest'
import fixture from '../fixtures/synthetic-monthly-returns-v1.json'
import { historicalRisk, monthLabel, pairRisk, readHistory, replayHistory } from './historicalRisk'
import { samplePortfolio } from './portfolio'

const now = new Date('2024-06-15T06:00:00Z')
const [a, b] = fixture.series
const parse = (value: unknown = fixture, clock = now) => readHistory(JSON.stringify(value), clock)
const preview = (value: unknown = fixture) => historicalRisk(parse(value), samplePortfolio)

test('hand-calculated sample volatilities and Pearson correlation survive row reordering', () => {
  const result = preview({ ...fixture, series: [
    { ...a, returns: [...a.returns].reverse() },
    { ...b, returns: [...b.returns.slice(11), ...b.returns.slice(0, 11)] },
  ] })
  const [left, right] = result.holdings
  const annualScale = Math.sqrt(36 * 12 / 35)
  expect(left.volatility).toBeCloseTo(.02 * annualScale, 10)
  expect(right.volatility).toBeCloseTo(Math.sqrt(.0013) * annualScale, 10)
  expect(right.series!.logs.slice(0, 4)).toEqual([.01, -.05, .05, -.01].map(value => expect.closeTo(value, 10)))
  const pair = pairRisk(left.series, right.series)
  expect(pair.correlation).toBeCloseTo(2 / Math.sqrt(13), 10)
  expect(pair.period).toEqual({ start: 2021 * 12, end: 2024 * 12 - 1, count: 36 })
})

test('converted returns remain in KRW and local returns use the declared FX direction exactly once', () => {
  const returns = b.returns.map(row => {
    if (!('fxStart' in row)) throw new Error('The synthetic USD series requires FX observations.')
    return { month: row.month, totalReturn: (1 + row.totalReturn) * row.fxEnd / row.fxStart - 1 }
  })
  const converted = { ...b, fx: { mode: 'converted', source: b.fx.source }, returns }
  expect(preview({ ...fixture, series: [a, converted] }).holdings[1].volatility)
    .toBeCloseTo(preview().holdings[1].volatility!, 10)

  const invalid = [
    [{ ...converted, returns: b.returns }, '별도 환율'],
    [{ ...b, fx: { ...b.fx, quote: 'USD_PER_KRW' } }, '환율 방향'],
    [{ ...b, returns: [{ ...b.returns[0], fxStart: 0 }, ...b.returns.slice(1)] }, '양의 유한한'],
    [{ ...b, returns: [b.returns[0], { ...b.returns[1], fxStart: 1400 }, ...b.returns.slice(2)] }, '직전 월말 환율'],
  ] as const
  for (const [series, reason] of invalid) {
    expect(preview({ ...fixture, series: [a, series] }).holdings[1].reason).toContain(reason)
  }
})

function window(first: number, size: number, log: (i: number) => number) {
  return {
    startMonth: monthLabel(first),
    endMonth: monthLabel(first + size - 1),
    returns: Array.from({ length: size }, (_, i) => ({ month: monthLabel(first + i), totalReturn: Math.expm1(log(i)) })),
  }
}

test('correlation centers only aligned months and reports too few shared months or zero shared variance', () => {
  const start = 2020 * 12
  const log = (i: number) => i % 2 ? .02 : -.02
  const left = { ...a, ...window(start, 37, i => i ? log(i) : .6) }
  const right = { ...a, symbol: b.symbol, ...window(start + 1, 37, i => i === 36 ? -.6 : 2 * log(i + 1)) }
  const getPair = (other: unknown) => {
    const { holdings: [x, y] } = preview({ ...fixture, series: [left, other] })
    return pairRisk(x.series, y.series)
  }
  const aligned = getPair(right)
  expect(aligned.correlation).toBeCloseTo(1)
  expect(aligned.period).toEqual({ start: start + 1, end: start + 36, count: 36 })
  const short = getPair({ ...right, ...window(start + 2, 36, log) })
  expect(short).toMatchObject({ correlation: null, period: { count: 35 }, reason: expect.stringContaining('공통 이력 부족') })
  const zero = getPair({ ...right, ...window(start + 1, 37, i => i === 36 ? .5 : .01) })
  expect(zero).toMatchObject({ correlation: null, reason: expect.stringContaining('분산이 0') })
  expect(getPair({ ...right, ...window(start + 37, 8, log) }).period?.count).toBe(0)
})

test('end of month is inclusive for the file date, with UTC excluding the current month', () => {
  const series = [{ ...a, ...window(2024 * 12 + 1, 1, () => 0) }]
  const document = { ...fixture, series, asOf: '2024-02-29' }
  const at = (date: string, input = document) => parse(input, new Date(date)).series.get(a.symbol)
  expect(at('2024-03-01T00:00:00Z')).toMatchObject({ logs: [0] })
  expect(at('2024-02-29T23:59:59Z')).toMatchObject({ reason: expect.stringContaining('아직 끝나지 않은 월') })
  expect(at('2024-03-01T00:00:00Z', { ...document, asOf: '2024-02-28' }))
    .toMatchObject({ reason: expect.stringContaining('자료 기준일 이후') })
  expect(() => parse({ ...fixture, asOf: '2023-02-29' })).toThrow('유효한 날짜')
  expect(() => parse({ ...fixture, asOf: '2024-06-16' })).toThrow('오늘까지')
  expect(monthLabel(parse().lastCompleted)).toBe('2024-05')
  expect(monthLabel(preview().holdings[0].series!.end)).toBe('2023-12')
})

test('duplicate, malformed, missing and out-of-range months never become observations', () => {
  const reason = (returns: unknown[]) => preview({ ...fixture, series: [{ ...a, returns }] }).holdings[0].reason
  expect(reason([...a.returns.slice(1), a.returns[1]])).toContain('2021-02 관측값이 중복')
  expect(reason(a.returns.slice(1))).toContain('2021-01 관측값이 누락')
  expect(reason(a.returns.filter(row => row.month !== '2022-05'))).toContain('2022-05 관측값이 누락')
  expect(reason(a.returns.slice(0, -1))).toContain('2023-12 관측값이 누락')
  expect(reason([{ ...a.returns[0], month: '2021-00' }])).toContain('유효한 월')
  expect(reason([{ ...a.returns[0], month: '2020-12' }])).toContain('이력 기간 밖')
  expect(reason([{ ...a.returns[0], month: '2024-06' }])).toContain('아직 끝나지 않은 월')
  expect(reason([{ ...a.returns[0], month: '2024-01' }])).toContain('자료 기준일 이후')
})

test('envelope, identifiers, currencies, adjustments, sources and total returns are validated', () => {
  expect(() => readHistory('{bad')).toThrow('JSON')
  expect(() => parse({ ...fixture, version: 2 })).toThrow('버전 1')
  expect(() => parse({ ...fixture, baseCurrency: 'USD' })).toThrow('기준 통화')
  expect(() => parse({ ...fixture, series: [a, a] })).toThrow('종목 이력이 중복')
  expect(() => parse({ ...fixture, series: [{ ...a, symbol: 'synth-a' }] })).toThrow('대문자 종목 코드')
  const invalid = [
    [{ instrumentCurrency: 'EUR' }, '종목 통화'],
    [{ instrumentCurrency: 'USD' }, '환율 처리'],
    [{ dividendsIncluded: false }, '배당 재투자'],
    [{ splitsAdjusted: false }, '배당 재투자'],
    [{ source: { name: '', reference: '' } }, '출처 이름'],
    [{ source: { ...a.source, reference: 'https://example.com' } }, 'synthetic:'],
    ...[-1, -2, '0.02', null].map(totalReturn =>
      [{ returns: [{ ...a.returns[0], totalReturn }] }, '총수익률'] as const),
  ] as const
  for (const [patch, reason] of invalid) {
    expect(preview({ ...fixture, series: [{ ...a, ...patch }] }).holdings[0].reason).toContain(reason)
  }
  const text = JSON.stringify(fixture).replace(/"totalReturn":-0\.019801326693/, '"totalReturn":1e309')
  expect(readHistory(text, now).series.get(a.symbol)).toMatchObject({ reason: expect.stringContaining('유한한') })
  const historicalSeries = { ...a, source: { ...a.source, reference: 'https://example.com/series/a' } }
  expect(preview({ ...fixture, kind: 'historical', series: [historicalSeries] }).holdings[0].reason).toBeNull()
  expect(preview({ ...fixture, kind: 'historical', series: [a] }).holdings[0].reason).toContain('공개 HTTPS')
})

test('coverage uses the complete current value including cash, with no fill or reweighting', () => {
  const before = structuredClone(samplePortfolio)
  expect(preview()).toMatchObject({ coveredKrw: 85_000_000, totalKrw: 100_000_000 })
  const incomplete = preview({ ...fixture, series: [a, { ...b, symbol: 'UNHELD' }] })
  expect(incomplete.coveredKrw).toBe(60_000_000)
  expect(incomplete.totalKrw).toBe(100_000_000)
  expect(incomplete.unmatched.map(([symbol]) => symbol)).toEqual(['UNHELD'])
  expect(incomplete.holdings[1]).toMatchObject({ volatility: null, reason: '종목 이력 없음' })
  const current = preview({ ...fixture, series: [
    { ...a, ...window(2021 * 12, 36, () => 0) },
    { ...b, endMonth: '2023-11', returns: b.returns.slice(0, -1) },
  ] })
  expect(current.holdings[0].volatility).toBe(0)
  expect(current.holdings[1]).toMatchObject({ volatility: null, reason: expect.stringContaining('이력 부족') })
  expect(current.coveredKrw).toBe(60_000_000)
  expect(samplePortfolio).toEqual(before)
})

test('historical buy and hold uses the current won values, excludes cash and requires all aligned positions', () => {
  const result = replayHistory(parse(), samplePortfolio, '2021-01', '2021-02')!
  expect(result.initialKrw).toBe(85_000_000)
  expect(result.points[0].valueKrw).toBeCloseTo(60_000_000 * Math.exp(-.02) + 25_000_000 * Math.exp(.01), 3)
  const expectedEnd = 85_000_000 * Math.exp(-.04)
  expect(result.points[1].valueKrw).toBeCloseTo(expectedEnd, 3)
  expect(result.maxDrawdown).toBeCloseTo(1 - Math.exp(-.04))
  expect(replayHistory(parse({ ...fixture, series: [a] }), samplePortfolio, '2021-01', '2021-02')).toBeNull()
  expect(replayHistory(parse(), samplePortfolio, '2020-12', '2021-02')).toBeNull()
})
