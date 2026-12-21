import { t as tr } from './i18n'
import { isRecord, maxHoldings, normalizedSymbol, totalKrw, validName, type Portfolio } from './portfolio'

export const minRiskMonths = 36
export const maxHistoryBytes = 2_000_000
const maxHistoryMonths = 360

type Source = { name: string, reference: string }
type Fx = { mode: 'none' } | { mode: 'converted' | 'convert', source: Source }
type Series = { source: Source, fx: Fx, start: number, end: number, logs: number[] }
type HistoryFile = {
  kind: 'historical' | 'synthetic'
  asOf: string
  lastCompleted: number
  series: Map<string, Series | { reason: string }>
}

function exactFields(value: unknown, ...fields: string[]): value is Record<string, unknown> {
  return isRecord(value) && Object.keys(value).length === fields.length &&
    fields.every(field => Object.hasOwn(value, field))
}

function monthIndex(value: unknown): number | null {
  if (typeof value !== 'string' || value.length !== 7 ||
      !/^\d{4}-(0[1-9]|1[0-2])$/.test(value) || value.startsWith('0000')) return null
  return Number(value.slice(0, 4)) * 12 + Number(value.slice(5)) - 1
}

export function monthLabel(month: number) {
  const year = String(Math.floor(month / 12)).padStart(4, '0')
  return year + '-' + String(month % 12 + 1).padStart(2, '0')
}

function calendarDate(value: unknown): Date | null {
  if (typeof value !== 'string' || value.length !== 10 || monthIndex(value.slice(0, 7)) === null ||
      !/^\d{4}-\d{2}-\d{2}$/.test(value)) return null
  const date = new Date(value + 'T00:00:00.000Z')
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value ? date : null
}

function parseSource(value: unknown, kind: HistoryFile['kind']): Source {
  if (!exactFields(value, 'name', 'reference') || !validName(value.name) || !value.name.trim() ||
      typeof value.reference !== 'string' || value.reference.length > 240 || /\s/.test(value.reference)) {
    throw new Error(tr("출처 이름과 참조 주소를 확인하세요."))
  }
  const { name, reference } = value
  if (kind === 'synthetic') {
    if (!/^synthetic:[a-zA-Z0-9._-]+$/.test(reference)) throw new Error(tr("합성 자료의 출처는 synthetic: 식별자가 필요합니다."))
  } else {
    const message = tr("출처의 공개 HTTPS 주소를 확인하세요.")
    let url: URL
    try { url = new URL(reference) } catch { throw new Error(message) }
    if (!reference.startsWith('https://') || !url.hostname || url.username || url.password) throw new Error(message)
  }
  return { name: name.trim(), reference }
}

function parseFx(value: unknown, currency: 'KRW' | 'USD', kind: HistoryFile['kind']): Fx {
  if (currency === 'KRW' && exactFields(value, 'mode') && value.mode === 'none') return { mode: 'none' }
  if (currency === 'USD' && exactFields(value, 'mode', 'source') && value.mode === 'converted') {
    return { mode: 'converted', source: parseSource(value.source, kind) }
  }
  if (currency === 'USD' && exactFields(value, 'mode', 'quote', 'source') && value.mode === 'convert') {
    if (value.quote !== 'KRW_PER_USD') throw new Error(tr("환율 방향은 1달러당 원화(KRW_PER_USD)여야 합니다."))
    return { mode: 'convert', source: parseSource(value.source, kind) }
  }
  throw new Error(tr("종목 통화와 환율 처리 방식이 일치하지 않습니다."))
}

function positive(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0
}

function parseSeries(value: unknown, kind: HistoryFile['kind'], lastCompleted: number, cutoff: number): Series {
  if (!exactFields(value, 'symbol', 'instrumentCurrency', 'dividendsIncluded', 'splitsAdjusted',
    'source', 'fx', 'startMonth', 'endMonth', 'returns')) throw new Error(tr("종목 이력의 필드가 규격과 다릅니다."))
  if (value.instrumentCurrency !== 'KRW' && value.instrumentCurrency !== 'USD') {
    throw new Error(tr("종목 통화는 KRW 또는 USD여야 합니다."))
  }
  if (value.dividendsIncluded !== true || value.splitsAdjusted !== true) {
    throw new Error(tr("배당 재투자와 분할이 반영된 총수익률이 필요합니다."))
  }
  const source = parseSource(value.source, kind)
  const fx = parseFx(value.fx, value.instrumentCurrency, kind)
  const start = monthIndex(value.startMonth)
  const end = monthIndex(value.endMonth)
  if (start === null || end === null || end < start || end - start >= maxHistoryMonths) {
    throw new Error(tr("이력의 시작·종료 월을 확인하세요. 최대 360개월입니다."))
  }
  function checkCutoff(month: number) {
    if (month > lastCompleted) throw new Error(tr("{0}은 아직 끝나지 않은 월입니다.", monthLabel(month)))
    if (month > cutoff) throw new Error(tr("{0}의 월말은 자료 기준일 이후입니다.", monthLabel(month)))
  }
  checkCutoff(end)
  if (!Array.isArray(value.returns) || value.returns.length > maxHistoryMonths) {
    throw new Error(tr("월별 관측값 배열은 360개까지 받을 수 있습니다."))
  }
  const months = new Map<number, { log: number, open?: number, close?: number }>()
  for (const row of value.returns) {
    if (!isRecord(row)) throw new Error(tr("월별 관측값의 형식을 확인하세요."))
    const month = monthIndex(row.month)
    if (month === null) throw new Error(tr("관측 월은 YYYY-MM 형식의 유효한 월이어야 합니다."))
    const label = monthLabel(month)
    checkCutoff(month)
    if (month < start || month > end) throw new Error(tr("{0}이 선언한 이력 기간 밖에 있습니다.", label))
    if (months.has(month)) throw new Error(tr("{0} 관측값이 중복됩니다.", label))
    if (typeof row.totalReturn !== 'number' || !Number.isFinite(row.totalReturn) || row.totalReturn <= -1) {
      throw new Error(tr("{0} 총수익률은 −100%보다 큰 유한한 소수여야 합니다.", label))
    }
    const log = Math.log1p(row.totalReturn)
    if (fx.mode === 'convert') {
      if (!exactFields(row, 'month', 'totalReturn', 'fxStart', 'fxEnd') || !positive(row.fxStart) || !positive(row.fxEnd)) {
        throw new Error(tr("{0}의 두 월말 환율은 양의 유한한 값이어야 합니다.", label))
      }
      const factor = row.fxEnd / row.fxStart
      const gross = (1 + row.totalReturn) * factor
      if (!positive(gross)) throw new Error(tr("{0}의 원화 환산 총수익률을 계산할 수 없습니다.", label))
      months.set(month, { log: log + Math.log(factor), open: row.fxStart, close: row.fxEnd })
    } else {
      if (!exactFields(row, 'month', 'totalReturn')) {
        throw new Error(tr("{0}은 원화 수익률입니다. 별도 환율이나 추가 필드를 넣을 수 없습니다.", label))
      }
      months.set(month, { log })
    }
  }
  const logs = []
  let previousClose: number | undefined
  for (let month = start; month <= end; month++) {
    const row = months.get(month)
    if (!row) throw new Error(tr("{0} 관측값이 누락되었습니다.", monthLabel(month)))
    if (previousClose !== undefined && previousClose !== row.open) {
      throw new Error(tr("{0}의 시작 환율이 직전 월말 환율과 다릅니다.", monthLabel(month)))
    }
    logs.push(row.log)
    previousClose = row.close
  }
  return { source, fx, start, end, logs }
}

export function readHistory(text: string, now = new Date()): HistoryFile {
  let raw: unknown
  try {
    raw = JSON.parse(text)
  } catch {
    throw new Error(tr("JSON 파일을 열 수 없습니다."))
  }
  if (!isRecord(raw) || raw.version !== 1) throw new Error(tr("월별 총수익률 파일 버전 1을 선택하세요."))
  if (!exactFields(raw, 'version', 'kind', 'baseCurrency', 'asOf', 'series') ||
      (raw.kind !== 'historical' && raw.kind !== 'synthetic')) {
    throw new Error(tr("파일 필드와 자료 유형을 확인하세요."))
  }
  if (raw.baseCurrency !== 'KRW') throw new Error(tr("기준 통화는 KRW여야 합니다."))
  const today = now.toISOString().slice(0, 10)
  const date = calendarDate(raw.asOf)
  if (!date || date > now) throw new Error(tr("자료 기준일은 오늘까지의 유효한 날짜(YYYY-MM-DD)여야 합니다."))
  if (!Array.isArray(raw.series) || !raw.series.length || raw.series.length > maxHoldings) {
    throw new Error(tr("종목 이력은 1~100개까지 받을 수 있습니다."))
  }
  const nextDay = new Date(date.getTime() + 86_400_000).toISOString().slice(0, 7)
  const cutoff = monthIndex(nextDay)! - 1
  const lastCompleted = monthIndex(today.slice(0, 7))! - 1
  const series: HistoryFile['series'] = new Map()
  for (const entry of raw.series) {
    const symbol = isRecord(entry) ? normalizedSymbol(entry.symbol) : null
    if (!symbol || symbol !== entry.symbol) throw new Error(tr("보유 목록과 같은 형식의 대문자 종목 코드가 필요합니다."))
    if (series.has(symbol)) throw new Error(tr("{0} 종목 이력이 중복됩니다.", symbol))
    try {
      series.set(symbol, parseSeries(entry, raw.kind, lastCompleted, cutoff))
    } catch (error) {
      series.set(symbol, { reason: error instanceof Error ? error.message : tr("종목 이력을 확인할 수 없습니다.") })
    }
  }
  return { kind: raw.kind, asOf: date.toISOString().slice(0, 10), lastCompleted, series }
}

function centered(values: number[]) {
  // Center relative to the first value so exactly constant series have zero variance.
  const first = values[0]
  const meanDelta = values.reduce((sum, value) => sum + (value - first), 0) / values.length
  return values.map(value => value - first - meanDelta)
}

export function historicalRisk(history: HistoryFile, portfolio: Portfolio) {
  let coveredKrw = 0
  const holdings = portfolio.holdings.map(holding => {
    const entry = history.series.get(holding.symbol)
    const series = entry && 'logs' in entry ? entry : undefined
    const volatility = series && series.logs.length >= minRiskMonths
      ? Math.hypot(...centered(series.logs)) * Math.sqrt(12 / (series.logs.length - 1))
      : null
    if (volatility !== null) coveredKrw += holding.valueKrw
    const reason = !entry ? tr("종목 이력 없음")
      : 'reason' in entry ? entry.reason
      : volatility === null ? tr("이력 부족 · 최소 {0}개월", minRiskMonths) : null
    return { holding, series, volatility, reason }
  })
  const symbols = new Set(holdings.map(row => row.holding.symbol))
  const unmatched = [...history.series].filter(([symbol]) => !symbols.has(symbol))
  return { holdings, coveredKrw, totalKrw: totalKrw(portfolio), unmatched }
}

export function pairRisk(left?: Series, right?: Series) {
  if (!left || !right) return { period: null, correlation: null, reason: tr("종목 이력 없음 또는 검증 실패") }
  const start = Math.max(left.start, right.start)
  const end = Math.min(left.end, right.end)
  const count = Math.max(0, end - start + 1)
  const period = { start, end, count }
  if (count < minRiskMonths) return { period, correlation: null, reason: tr("공통 이력 부족 · 최소 {0}개월", minRiskMonths) }

  const a = centered(left.logs.slice(start - left.start, end - left.start + 1))
  const b = centered(right.logs.slice(start - right.start, end - right.start + 1))
  const normA = Math.hypot(...a)
  const normB = Math.hypot(...b)
  if (!normA || !normB) return { period, correlation: null, reason: tr("공통 기간 수익률의 분산이 0") }
  const coefficient = a.reduce((sum, value, index) => sum + (value / normA) * (b[index] / normB), 0)
  return { period, correlation: Math.max(-1, Math.min(1, coefficient)), reason: null }
}

export function replayWindow(history: HistoryFile, portfolio: Portfolio) {
  const series = portfolio.holdings.map(holding => history.series.get(holding.symbol))
  const complete = series.filter(entry => entry !== undefined && 'logs' in entry)
  if (!complete.length || complete.length !== portfolio.holdings.length) return null
  const start = Math.max(...complete.map(entry => entry.start))
  const end = Math.min(...complete.map(entry => entry.end))
  return start <= end ? { start, end, series: complete } : null
}

export function replayHistory(history: HistoryFile, portfolio: Portfolio, from: string, to: string) {
  const window = replayWindow(history, portfolio)
  const start = monthIndex(from)
  const end = monthIndex(to)
  if (!window || start === null || end === null || start > end || start < window.start || end > window.end) return null
  // Replay today's recorded investments as the start of a buy-and-hold period.
  // Cash stays outside the replay unless it has its own observed investment.
  const values = portfolio.holdings.map(holding => holding.valueKrw)
  const initialKrw = values.reduce((total, value) => total + value, 0)
  let peak = initialKrw
  let maxDrawdown = 0
  const points = []
  for (let month = start; month <= end; month++) {
    let valueKrw = 0
    for (const [i, entry] of window.series.entries()) {
      values[i] *= Math.exp(entry.logs[month - entry.start])
      valueKrw += values[i]
    }
    if (!Number.isFinite(valueKrw)) return null
    peak = Math.max(peak, valueKrw)
    maxDrawdown = Math.max(maxDrawdown, 1 - valueKrw / peak)
    points.push({ month: monthLabel(month), valueKrw })
  }
  return { initialKrw, points, maxDrawdown, totalReturn: points[points.length - 1].valueKrw / initialKrw - 1 }
}
