export const maxHoldings = 100
export const maxValueKrw = 100_000_000_000
export const maxSymbolLength = 40
export const maxNameLength = 80
export const growthRange = [-30, 30] as const
export const volatilityRange = [0, 100] as const
export const equityExample = { growth: 6, volatility: 20 }
export const baseCorrelation = 50

export type Holding = typeof equityExample & {
  symbol: string
  name: string
  valueKrw: number
}

export type SnapshotSource = {
  holdingsAt: string
  valuedAt: string | null
  observedAt: string | null
  hasWarnings: boolean
  demo: boolean
  edited: boolean
}

export type Portfolio = {
  holdings: Holding[]
  cashKrw: number
  cashGrowth: number
  correlation: number
  source: SnapshotSource | null
}

export type SavedPortfolio = { portfolio: Portfolio, linked: boolean }

export type Investment = { initialKrw: number, growth: number, volatility: number }

export const emptyPortfolio: Portfolio = {
  holdings: [], cashKrw: 0, cashGrowth: 2, correlation: baseCorrelation, source: null,
}

export const samplePortfolio: Portfolio = {
  ...emptyPortfolio,
  holdings: [
    { symbol: 'SYNTH-A', name: '가상 주식형 ETF', valueKrw: 60_000_000, growth: 6, volatility: 18 },
    { symbol: 'SYNTH-B', name: '가상 해외 주식', valueKrw: 25_000_000, growth: 8, volatility: 30 },
  ],
  cashKrw: 15_000_000,
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function normalizedSymbol(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const symbol = value.trim().toUpperCase()
  return symbol.length <= maxSymbolLength && /^[A-Z0-9][A-Z0-9._-]*$/.test(symbol) ? symbol : null
}

export function validName(value: unknown): value is string {
  return typeof value === 'string' && value.length <= maxNameLength &&
    !/[\u0000-\u001f\u007f-\u009f\ud800-\udfff]/u.test(value)
}

export function validMoney(value: unknown, min = 0): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= min && value <= maxValueKrw
}

export function validPercent(value: unknown, [min, max]: readonly [number, number]): value is number {
  return typeof value === 'number' && Number.isInteger(value * 10) && value >= min && value <= max
}

function validHolding(value: unknown): value is Holding {
  return isRecord(value) && Object.keys(value).length === 5 && typeof value.symbol === 'string' &&
    normalizedSymbol(value.symbol) === value.symbol && validName(value.name) && validMoney(value.valueKrw, 1) &&
    validPercent(value.growth, growthRange) && validPercent(value.volatility, volatilityRange)
}

function validSource(value: unknown): value is SnapshotSource | null {
  const isIso = (time: unknown) => typeof time === 'string' &&
    /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/.test(time) && Number.isFinite(Date.parse(time))
  return value === null || (isRecord(value) && Object.keys(value).length === 6 &&
    isIso(value.holdingsAt) && (value.valuedAt === null || isIso(value.valuedAt)) &&
    (value.observedAt === null || isIso(value.observedAt)) && typeof value.hasWarnings === 'boolean' &&
    typeof value.demo === 'boolean' && typeof value.edited === 'boolean')
}

export function totalKrw(portfolio: Portfolio) {
  return portfolio.holdings.reduce((total, row) => total + row.valueKrw, portfolio.cashKrw)
}

export function validPortfolio(value: unknown): value is Portfolio {
  if (!isRecord(value) || Object.keys(value).length !== 5 || !Array.isArray(value.holdings) ||
      value.holdings.length > maxHoldings || !value.holdings.every(validHolding) ||
      new Set(value.holdings.map(row => row.symbol)).size !== value.holdings.length ||
      !validMoney(value.cashKrw) || !validPercent(value.cashGrowth, growthRange) ||
      !validPercent(value.correlation, [0, 100]) || !validSource(value.source)) return false
  return validMoney(totalKrw(value as Portfolio))
}

export function validSavedPortfolio(value: unknown): value is SavedPortfolio {
  return isRecord(value) && Object.keys(value).length === 2 && validPortfolio(value.portfolio) &&
    typeof value.linked === 'boolean' && (!value.linked || totalKrw(value.portfolio) > 0)
}

export function investmentFor(portfolio: Portfolio): Investment | undefined {
  const initialKrw = totalKrw(portfolio)
  if (!initialKrw) return undefined
  let growth = portfolio.cashKrw / initialKrw * portfolio.cashGrowth
  let weightedVolatility = 0
  let squaredVolatility = 0
  for (const holding of portfolio.holdings) {
    const weight = holding.valueKrw / initialKrw
    growth += weight * holding.growth
    const risk = weight * holding.volatility
    weightedVolatility += risk
    squaredVolatility += risk ** 2
  }
  const correlation = portfolio.correlation / 100
  const volatility = Math.sqrt((1 - correlation) * squaredVolatility + correlation * weightedVolatility ** 2)
  return { initialKrw, growth, volatility }
}
