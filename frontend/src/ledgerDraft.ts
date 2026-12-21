import { t as tr } from './i18n'
export type Quote = { krw_per_usd: string, as_of: string, source: string }
export type Values = Record<string, string | number | boolean | null | Quote>
export const ledgerPanes = ['accounts', 'assets', 'buckets', 'liabilities', 'deposits', 'journal'] as const
export type Pane = typeof ledgerPanes[number]
export type Workbook = Record<Pane, Values[]> & { version: 1 | 2, as_of: string, spending_krw: number | null, concentration_bps: number | null }
export const journalLimit = 500
export const paneLimits: Record<Pane, number> = { accounts: 100, buckets: 100, assets: 200, liabilities: 100, deposits: 100, journal: journalLimit }
export function workbookError(book: Workbook) {
  const day = new Date(book.as_of + 'T00:00:00Z')
  if (!/^\d{4}-\d{2}-\d{2}$/.test(book.as_of) || book.as_of < '0001-01-01' || !Number.isFinite(day.getTime()) || day.toISOString().slice(0, 10) !== book.as_of) return tr("기준일을 확인하세요.")
  if (book.spending_krw !== null && (!Number.isSafeInteger(book.spending_krw) || book.spending_krw < 0 || book.spending_krw > 100_000_000_000)) return tr("생활비는 0~100,000,000,000원의 정수여야 합니다.")
  if (book.concentration_bps !== null && (!Number.isSafeInteger(book.concentration_bps) || book.concentration_bps < 0 || book.concentration_bps > 10000)) return tr("집중도는 0~10000bp의 정수여야 합니다.")
  for (const pane of ledgerPanes) if (book[pane].length > paneLimits[pane]) return tr("{0}: 최대 {1}개까지 입력하세요.", pane, paneLimits[pane])
  return ''
}
export const rowKey = (pane: Pane, row: Values) => String(pane === 'deposits' ? row.asset_id : row.id) + (pane === 'journal' ? ':' + row.version : '')
const same = (a: unknown, b: unknown): boolean => {
  if (a === b) return true
  if (!a || !b || typeof a !== 'object' || typeof b !== 'object') return false
  const keys = Object.keys(a)
  return keys.length === Object.keys(b).length && keys.every(key => same((a as Record<string, unknown>)[key], (b as Record<string, unknown>)[key]))
}
export function ledgerDiff(base: Workbook, next: Workbook) {
  const rows: { pane: Pane | 'settings', added: number, removed: number, changed: number }[] = ledgerPanes.map(pane => {
    if (pane === 'journal') {
      const groups = (entries: Values[]) => {
        const result = new Map<string, Values[]>()
        for (const entry of entries) result.set(String(entry.id), [...(result.get(String(entry.id)) ?? []), entry])
        return result
      }
      const stored = new Map<string | symbol, Values[]>(groups(base.journal))
      let added = 0
      for (const [id, entries] of groups(next.journal)) {
        const published = stored.get(id) ?? []
        const common = Math.min(published.length, entries.length)
        const aligned = same(published.slice(0, common), entries.slice(0, common))
        if (aligned && !entries[0].restored_from) {
          const additions = entries.slice(published.length)
          added += additions.length
          stored.set(id, published.concat(additions))
        } else {
          const source = entries[0].restored_from ?? id
          const content = (entry: Values) => Object.fromEntries(Object.entries(entry).filter(([key]) => !['id', 'restored_from'].includes(key)))
          const branch = [...stored.entries()].find(([, rows]) => rows[0].restored_from === source &&
            same(rows.slice(0, Math.min(rows.length, entries.length)).map(content), entries.slice(0, Math.min(rows.length, entries.length)).map(content)))
          if (branch) {
            const additions = entries.slice(branch[1].length).map(row => ({ ...row, id: branch[1][0].id, restored_from: source }))
            added += additions.length
            stored.set(branch[0], branch[1].concat(additions))
          } else {
            const additions = aligned ? entries.slice(published.length) : entries.map(row => ({ ...row, restored_from: source }))
            added += additions.length
            stored.set(aligned ? id : Symbol('branch'), (aligned ? published : []).concat(additions))
          }
        }
      }
      return { pane, added, changed: 0, removed: 0 }
    }
    const old = new Map(base[pane].map(row => [rowKey(pane, row), row]))
    const incoming = new Map(next[pane].map(row => [rowKey(pane, row), row]))
    return { pane, added: next[pane].filter(row => !old.has(rowKey(pane, row))).length,
      removed: base[pane].filter(row => !incoming.has(rowKey(pane, row))).length,
      changed: next[pane].filter(row => old.has(rowKey(pane, row)) && !same(row, old.get(rowKey(pane, row)))).length }
  })
  rows.push({ pane: 'settings', added: 0, removed: 0, changed: (['as_of', 'spending_krw', 'concentration_bps'] as const).filter(key => !same(base[key], next[key])).length })
  return rows
}
export function csvChange(book: Workbook, rows: Values[], account: string, replace = false) {
  const incoming = new Set(rows.map(row => row.id))
  const old = new Map(book.assets.map(row => [row.id, row]))
  let lostQuotes = 0
  const assets = book.assets.filter(row => !replace || row.account_id !== account || !row.csv_code || incoming.has(row.id))
  const result = new Map(assets.map(row => [row.id, row]))
  for (const row of rows) {
    const prior = old.get(row.id)
    const quote = typeof prior?.quote === 'object' && prior.quote && row.currency === 'USD' && prior.quote.as_of <= String(row.valuation_date) ? prior.quote : null
    if (prior?.quote && !quote) lostQuotes++
    result.set(row.id, { ...row, bucket_id: prior?.bucket_id ?? null, quote })
  }
  return { book: { ...book, assets: [...result.values()] },
    added: rows.filter(row => !old.has(row.id)).length, replaced: rows.filter(row => old.has(row.id)).length,
    absent: book.assets.filter(row => row.account_id === account && row.csv_code && !incoming.has(row.id)).length, lostQuotes }
}
export function referencedCount(book: Workbook, pane: Pane, row: Values) {
  if (pane === 'accounts') return book.assets.filter(asset => asset.account_id === row.id).length
  if (pane === 'buckets') return book.assets.filter(asset => asset.bucket_id === row.id).length
  if (pane === 'assets') return book.deposits.filter(deposit => deposit.asset_id === row.id).length
  return 0
}
export function itemError(book: Workbook, pane: Pane, item: Values, editing?: Values) {
  if ((!editing || pane === 'journal') && book[pane].length >= paneLimits[pane]) return tr("{0}: 최대 {1}개까지 입력하세요.", pane, paneLimits[pane])
  for (const [field, value] of Object.entries(item)) {
    if (typeof value === 'string' && /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/.test(value)) return tr("{0}: 제어문자는 사용할 수 없습니다.", field)
    if (typeof value === 'number' && (!Number.isSafeInteger(value) || value < 0 || value > (field.endsWith('_bps') ? 10000 : field === 'version' ? 200 : 100_000_000_000))) return tr("{0}: 입력 상한을 확인하세요.", field)
  }
  if (pane === 'accounts' && item.isa_variant && item.type !== 'isa') return tr("isa_variant: ISA 계좌에서만 가입 유형을 지정하세요.")
  if (pane === 'accounts' && (String(item.opened) > book.as_of || (item.maturity && String(item.maturity) <= String(item.opened)))) return tr("opened/maturity: 개설일·만기일·기준일 관계를 확인하세요.")
  if (pane === 'assets') {
    const account = book.accounts.find(row => row.id === item.account_id)
    if (!account || String(item.valuation_date) < String(account.opened) || String(item.valuation_date) > book.as_of) return tr("valuation_date: 계좌 개설일부터 장부 기준일 사이의 평가일이 필요합니다.")
    if (item.quote && typeof item.quote === 'object' && (item.currency !== 'USD' || item.quote.as_of > String(item.valuation_date))) return tr("quote: 원화에는 환율을 사용할 수 없고 환율일은 평가일 이하여야 합니다.")
    if (editing && book.deposits.some(row => row.asset_id === item.id) && (item.type !== 'deposit' || item.currency !== 'KRW')) return tr("type: 예적금 계약이 연결된 자산의 종류·통화는 바꿀 수 없습니다.")
  }
  if (pane === 'deposits') {
    if (book.deposits.some(row => row !== editing && row.asset_id === item.asset_id)) return tr("asset_id: 이미 예적금 계약이 있는 자산입니다.")
    const days = (Date.parse(String(item.matures)) - Date.parse(String(item.opens))) / 86400000
    if (!(days > 0 && days <= 365 * 30)) return tr("matures: 가입일 이후 30년 이내 만기가 필요합니다.")
  }
  if (pane === 'journal' && (book.journal.length >= journalLimit || String(item.as_of) > book.as_of)) return tr("journal: 잔여량과 관측일을 확인하세요.")
  return ''
}
