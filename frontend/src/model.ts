import { t as tr, localeTag } from './i18n'
import type { Investment } from './portfolio'

// Cash flows are expressed in today's 만원. A year runs from one birthday to the next.
export const example = {
  age: 35, retirement: 60, end: 95, assets: 15000, saving: 200, spending: 300,
  pension: 100, pensionAge: 65, growth: 6, retiredGrowth: 4, volatility: 10, inflation: 2,
}
export type Plan = typeof example & { retiredVolatility?: number }
export type Field = keyof Plan
export type Basis = 'real' | 'nominal'

export function limits(p: Plan): Record<Field, [number, number]> {
  return {
    age: [18, 79], retirement: [p.age + 1, 85], end: [p.retirement + 1, 110],
    assets: [0, 10000000], saving: [0, 100000], spending: [1, 100000],
    pension: [0, 100000], pensionAge: [45, 90],
    growth: [-10, 20], retiredGrowth: [-10, 20], volatility: [0, 35], retiredVolatility: [0, 100], inflation: [0, 10],
  }
}

export function validPlan(value: unknown): value is Plan {
  if (!value || typeof value !== 'object') return false
  const plan = value as Plan
  const bounds = limits(plan)
  return Object.keys(value).every(key => key in bounds) &&
    (Object.keys(bounds) as Field[]).every(key => {
      const [min, max] = bounds[key]
      const n = plan[key]
      if (key === 'retiredVolatility' && n === undefined) return true
      return typeof n === 'number' && Number.isFinite(n) && n >= min && n <= max &&
        (rateFields.includes(key) ? Number.isInteger(n * 10) : Number.isInteger(n))
    })
}

export const rateFields: Field[] = ['growth', 'retiredGrowth', 'volatility', 'retiredVolatility', 'inflation']
export const pathCount = 2000
export const seed = 714091
export const modelVersion = 1

export type Point = {
  age: number, p10: number, p25: number, median: number, p75: number, p90: number
}
export type Forecast = {
  points: Point[], successes: number, budget: number, depletionAge: number | null,
}

function normalGenerator() {
  let state = seed
  function uniform() {
    state ^= state << 13
    state ^= state >>> 17
    state ^= state << 5
    return ((state >>> 0) + 0.5) / 4294967296
  }
  return () => Math.sqrt(-2 * Math.log(uniform())) * Math.cos(2 * Math.PI * uniform())
}

function drift(mean: number, volatility: number, inflation: number) {
  return (Math.log1p(mean / 100) - volatility ** 2 / 2 - Math.log1p(inflation / 100)) / 12
}

// E[exp(mu + sigma Z)] cancels the variance correction. Savings arrive at month end.
export function expectedAccumulation(p: Plan, investment: Investment, years: number) {
  if (investment && (!Number.isFinite(investment.initialKrw) || !Number.isFinite(investment.growth) || !Number.isFinite(investment.volatility))) throw new Error(tr("포트폴리오 입력은 유한한 범위여야 합니다."))
  if (!Number.isInteger(years) || years < 0 || years > p.retirement - p.age) throw new RangeError('years')
  const factor = Math.exp(drift(investment.growth, 0, p.inflation))
  let balance = investment.initialKrw / 10000
  for (let month = 0; month < years * 12; month++) balance = balance * factor + p.saving
  return balance
}

// Stop the path at the first missed payment. Separately, discounted cash flows
// give the maximum level spending that leaves every monthly balance non-negative.
export function forecast(p: Plan, investment?: Investment): Forecast {
  if (investment && (!Number.isFinite(investment.initialKrw) || investment.initialKrw < 0 || investment.initialKrw > 100_000_000_000 || !Number.isFinite(investment.growth) || investment.growth < -30 || investment.growth > 30 || !Number.isFinite(investment.volatility) || investment.volatility < 0 || investment.volatility > 100)) throw new Error(tr("포트폴리오 입력은 유한한 범위여야 합니다."))
  if (!validPlan(p)) throw new Error(tr("계산 조건의 범위를 확인해 주세요."))
  const normal = normalGenerator()
  const initial = investment ? investment.initialKrw / 10000 : p.assets
  const sigma = (investment?.volatility ?? p.volatility) / 100
  const retiredSigma = (p.retiredVolatility ?? investment?.volatility ?? p.volatility) / 100
  const noise = sigma / Math.sqrt(12)
  const retiredNoise = retiredSigma / Math.sqrt(12)
  const before = drift(investment?.growth ?? p.growth, sigma, p.inflation)
  const after = drift(p.retiredGrowth, retiredSigma, p.inflation)
  const years = p.end - p.age
  const balances = Array.from({ length: years + 1 }, () => new Float64Array(pathCount))
  const budgets = new Float64Array(pathCount)
  const failures: number[] = []
  balances[0].fill(initial)
  for (let i = 0; i < pathCount; i++) {
    let assets = initial
    let funded = true
    let discount = 1
    let annuity = 0
    let resources = 0
    let budget = Infinity
    for (let year = 0; year < years; year++) {
      const age = p.age + year
      const retired = age >= p.retirement
      const pension = age >= p.pensionAge ? p.pension : 0
      const mu = retired ? after : before
      if (age === p.retirement) resources = assets
      for (let month = 0; month < 12; month++) {
        const factor = Math.exp(mu + (retired ? retiredNoise : noise) * normal())
        if (!retired) {
          assets = assets * factor + p.saving
          continue
        }
        discount /= factor
        annuity += discount
        resources += pension * discount
        budget = Math.min(budget, resources / annuity)
        if (funded) {
          assets = assets * factor + pension - p.spending
          if (assets < -1e-8) {
            funded = false
            failures.push(age + (month + 1) / 12)
          }
          assets = Math.max(0, assets)
        }
      }
      balances[year + 1][i] = assets
    }
    budgets[i] = budget
  }
  const points = balances.map((row, year) => {
    row.sort()
    return {
      age: p.age + year, p10: row[pathCount / 10 - 1], p25: row[pathCount / 4 - 1],
      median: (row[pathCount / 2 - 1] + row[pathCount / 2]) / 2,
      p75: row[pathCount * 3 / 4 - 1], p90: row[pathCount * 9 / 10 - 1],
    }
  })
  failures.sort((a, b) => a - b)
  budgets.sort()
  return {
    points, successes: pathCount - failures.length,
    budget: Math.floor(budgets[pathCount / 10] + 1e-8),
    depletionAge: failures.length
      ? (failures[Math.floor((failures.length - 1) / 2)] + failures[Math.floor(failures.length / 2)]) / 2
      : null,
  }
}

export function adjust(p: Plan, basis: Basis, age: number) {
  return basis === 'real' ? 1 : (1 + p.inflation / 100) ** (age - p.age)
}

export function money(value: number) {
  if (value > 0 && value < 1) return Math.round(value * 10000).toLocaleString(localeTag())
  value = Math.round(value)
  if (Math.round(value / 10000 * 100) / 100 >= 10000) return tr("{0}조", (value / 100000000).toLocaleString('ko-KR', { maximumFractionDigits: 2 }))
  if (value >= 10000) return tr("{0}억", (value / 10000).toLocaleString('ko-KR', { maximumFractionDigits: 2 }))
  return tr("{0}만", Math.round(value).toLocaleString('ko-KR'))
}

export function percent(successes: number) {
  return `${Number((100 * successes / pathCount).toFixed(2))}%`
}
