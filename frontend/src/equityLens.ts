import { t as tr } from './i18n'
import {
  emptyPortfolio, equityExample, isRecord, maxHoldings, maxNameLength, maxValueKrw, normalizedSymbol,
  validName, validPortfolio, type Holding, type Portfolio,
} from './portfolio'

export const maxSnapshotBytes = 2_000_000

function number(value: unknown): number | null {
  const parsed = typeof value === 'number' ? value :
    typeof value === 'string' && value.length <= 64 &&
    /^\+?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/.test(value.trim()) ? Number(value) : NaN
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : null
}

function date(value: unknown, now: number): string | null {
  if (typeof value !== 'string' || value.length > 40 ||
      !/^\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)$/.test(value)) return null
  const time = Date.parse(value)
  if (!Number.isFinite(time) || time > now + 300_000) return null
  const datePart = value.slice(0, 10)
  const calendarDate = Date.parse(datePart)
  if (!Number.isFinite(calendarDate) || new Date(calendarDate).toISOString().slice(0, 10) !== datePart) return null
  return new Date(time).toISOString()
}

// The native manual snapshot contains strings, null, objects and arrays only.
// This matches the producer's UTF-8 JSON with sorted keys and compact separators.
function canonicalManual(value: unknown, depth = 0): string {
  if (depth > 5) throw new Error(tr("수기 저장본의 구조를 확인해 주세요."))
  if (typeof value === 'string' || value === null) return JSON.stringify(value)
  if (Array.isArray(value)) return '[' + value.map(item => canonicalManual(item, depth + 1)).join(',') + ']'
  if (isRecord(value)) {
    return '{' + Object.keys(value).sort().map(key =>
      JSON.stringify(key) + ':' + canonicalManual(value[key], depth + 1),
    ).join(',') + '}'
  }
  throw new Error(tr("수기 저장본의 구조를 확인해 주세요."))
}

async function unwrap(value: unknown): Promise<{ snapshot: Record<string, unknown>, manual: boolean }> {
  if (!isRecord(value)) throw new Error(tr("EquityLens의 포트폴리오 JSON을 선택해 주세요."))
  if (!('snapshot' in value)) return { snapshot: value, manual: false }
  const { snapshot, version, checksum } = value
  if (version !== 2 || !isRecord(snapshot) || snapshot.holdings_source !== 'manual' ||
      typeof checksum !== 'string' || !/^[a-f0-9]{64}$/.test(checksum)) {
    throw new Error(tr("latest_portfolio.json 또는 EquityLens의 수기 portfolio.json을 선택해 주세요."))
  }
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(canonicalManual(snapshot)))
  const hash = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('')
  if (hash !== checksum) throw new Error(tr("수기 저장본의 체크섬이 일치하지 않습니다. EquityLens에서 다시 저장해 주세요."))
  return { snapshot, manual: true }
}

function closeEnough(actual: number, reported: number) {
  return Math.abs(actual - reported) <= Math.max(1, actual * 1e-8)
}

export async function importEquityLens(raw: string, now = Date.now()): Promise<Portfolio> {
  let value: unknown
  try {
    value = JSON.parse(raw.replace(/^\uFEFF/, ''))
  } catch {
    throw new Error(tr("JSON을 읽을 수 없습니다. EquityLens에서 저장한 파일을 선택해 주세요."))
  }
  const { snapshot, manual } = await unwrap(value)
  const rows = snapshot.positions
  const holdingsAt = date(snapshot.as_of, now)
  const reportedTotal = number(snapshot.calculated_equity_value_krw)
  if (!holdingsAt || !Array.isArray(rows) || !rows.length || rows.length > maxHoldings ||
      (!manual && reportedTotal === null)) {
    throw new Error(tr("기준 시각, 보유 종목과 원화 평가액을 확인해 주세요. 지원 파일은 latest_portfolio.json과 수기 portfolio.json입니다."))
  }

  const fx = isRecord(snapshot.fx) ? snapshot.fx : null
  const usdKrw = number(fx?.midRate)
  const fxObserved = date(fx?.validFrom, now)
  const valuedAt = date(snapshot.valuation_at, now)
  const holdings: Holding[] = []
  const observations: (string | null)[] = []
  const symbols = new Set<string>()
  let total = 0

  for (const [index, row] of rows.entries()) {
    const error = () => new Error(tr("{0}번째 종목의 코드·수량·가격·통화 또는 원화 평가액을 확인해 주세요.", index + 1))
    if (!isRecord(row) || (row.currency !== 'KRW' && row.currency !== 'USD')) throw error()
    const symbol = normalizedSymbol(row.symbol)
    const quantity = number(row.quantity)
    const price = number(row.price)
    if (!symbol || symbols.has(symbol) || quantity === null || price === null || (quantity > 0 && price === 0)) throw error()

    const rate = row.currency === 'KRW' ? 1 : usdKrw
    if (rate === 0 || ((manual || snapshot.fx != null) && rate === null)) throw error()
    const calculated = rate === null ? null : quantity * price * rate
    const reported = number(row.value_krw ?? row.val_krw)
    const amount = manual ? calculated : reported
    if (amount === null || !Number.isFinite(amount) || amount > maxValueKrw ||
        (calculated !== null && (!Number.isFinite(calculated) || !closeEnough(calculated, amount))) ||
        (quantity === 0 && amount !== 0) || (quantity > 0 && amount === 0)) throw error()
    symbols.add(symbol)
    total += amount
    if (amount === 0) continue
    const name = typeof row.name === 'string' ? row.name.trim().slice(0, maxNameLength).replace(/[\ud800-\udbff]$/, '') : ''
    if (!validName(name) || Math.round(amount) < 1) throw error()
    holdings.push({ symbol, name, valueKrw: Math.round(amount), ...equityExample })
    observations.push(date(row.price_at, now))
    if (row.currency === 'USD') observations.push(fxObserved)
  }
  if (reportedTotal !== null && !closeEnough(total, reportedTotal)) {
    throw new Error(tr("종목별 원화 평가액 합계가 파일의 총액과 일치하지 않습니다."))
  }

  const demo = snapshot.holdings_source === 'demo' ||
    (typeof snapshot.scope === 'string' && snapshot.scope.includes(tr("가상")))
  const observedAt = observations.some(time => time === null)
    ? null : (observations as string[]).sort()[0] ?? null
  const hasWarnings = Boolean(snapshot.refresh_error || snapshot.fallback_reason ||
    ['cached', 'research'].includes(String(snapshot.holdings_source)) ||
    [snapshot.warnings, snapshot.snapshot_warnings].some(warnings => Array.isArray(warnings) && warnings.length))
  const portfolio: Portfolio = {
    ...emptyPortfolio, holdings,
    source: { holdingsAt, valuedAt, observedAt, hasWarnings, demo, edited: false },
  }
  if (!holdings.length || !validPortfolio(portfolio)) {
    throw new Error(tr("평가액이 있는 종목과 지원 범위 내의 합계가 필요합니다."))
  }
  return portfolio
}
