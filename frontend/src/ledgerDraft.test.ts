import { expect, test } from 'vitest'
import { csvChange, itemError, journalLimit, ledgerDiff, referencedCount, rowKey, workbookError, type Workbook } from './ledgerDraft'
const book = (): Workbook => ({ version: 1, as_of: '2026-12-20', spending_krw: null, concentration_bps: null,
  accounts: [{ id: 'a', opened: '2020-01-01' }], buckets: [], deposits: [], liabilities: [], journal: [],
  assets: [{ id: 'dollar', account_id: 'a', csv_code: 'USD', type: 'equity', currency: 'USD', valuation_date: '2026-12-20',
    minor_value: 50, bucket_id: null, quote: { krw_per_usd: '1400', as_of: '2026-12-19', source: 'https://example.org/' } },
    { id: 'gone', account_id: 'a', csv_code: 'GONE' }, { id: 'manual', account_id: 'a' }] })
test('CSV merge preserves quotes; managed replacement reports and removes absent rows, retaining manual assets', () => {
  const base = book(), rows = [{ ...base.assets[0], minor_value: 70, quote: null }]
  const merged = csvChange(base, rows, 'a')
  expect(merged.book.assets[0].quote).toEqual(base.assets[0].quote)
  expect(merged.absent).toBe(1); expect(merged.replaced).toBe(1)
  expect(merged.book.assets).toHaveLength(3)
  const replaced = csvChange(base, rows, 'a', true)
  expect(replaced.book.assets.map(row => row.id)).toEqual(['dollar', 'manual'])
  expect(csvChange(base, [{ ...rows[0], currency: 'KRW' }], 'a').lostQuotes).toBe(1)
})
test('stable identity, reference guards and field validations protect edits', () => {
  const base = book()
  expect(rowKey('assets', base.assets[0])).toBe('dollar')
  expect(referencedCount(base, 'accounts', base.accounts[0])).toBe(3)
  base.deposits = [{ asset_id: 'dollar' }]
  expect(itemError(base, 'assets', { ...base.assets[0], type: 'cash' }, base.assets[0])).toContain('type')
  expect(itemError(base, 'deposits', { asset_id: 'dollar' })).toContain('이미')
  expect(itemError(base, 'liabilities', { balance_krw: 100_000_000_001 })).toContain('상한')
  expect(itemError(base, 'accounts', { opened: '2027-01-01' })).toContain('opened')
  expect(journalLimit).toBe(500)
})
test('conflict preview identifies changes even when counts stay the same', () => {
  const base = book(), next: Workbook = { ...base, assets: [{ ...base.assets[0], minor_value: 70 }, { id: 'new' }] }
  expect(ledgerDiff(base, next).find(row => row.pane === 'assets')).toMatchObject({ added: 1, removed: 2, changed: 1 })
})
test('root-only changes are included in conflict diff', () => {
  const base = book(), next = { ...base, as_of: '2026-12-19', spending_krw: 123, concentration_bps: 456 }
  expect(ledgerDiff(base, next).reduce((n, row) => n + row.changed, 0)).toBe(3)
})
test('B9 checks the per-pane limit before appending an item', () => {
  const base = book()
  base.buckets = Array.from({ length: 100 }, (_, i) => ({ id: String(i) }))
  expect(itemError(base, 'buckets', { id: 'new' })).toContain('100')
})
test.each([{ as_of: '2024-02-30' }, { as_of: '' }, { spending_krw: NaN }, { concentration_bps: 10001 }, { concentration_bps: .5 }])('B9 rejects invalid root settings: %j', patch => {
  expect(workbookError({ ...book(), ...patch })).not.toBe('')
})
test('B7 already restored journal branches add no duplicate rows', () => {
  const original = { id: 'journal', version: 1, title: 'original' }
  const restored = { ...original, id: 'branch', restored_from: 'journal', title: 'restored' }
  const base = { ...book(), journal: [original, restored] }
  expect(ledgerDiff(base, { ...book(), journal: [{ ...original, title: 'restored' }] }).find(row => row.pane === 'journal')?.added).toBe(0)
})
test('B7 diff counts divergent extensions against the accumulated branch history', () => {
  const original = { id: 'original', version: 1, title: 'original' }
  const branch = { ...original, id: 'branch', restored_from: 'original', title: 'restored' }
  const base = { ...book(), journal: [original, branch] }
  const incoming = ['a', 'b'].flatMap(id => [{ ...branch, id }, { ...branch, id, version: 2, title: id }])
  expect(ledgerDiff(base, { ...book(), journal: incoming }).find(row => row.pane === 'journal')?.added).toBe(3)
})
test('journal conflict diff previews preservation plus a full divergent branch', () => {
  const entry = { id: 'journal', version: 1, title: '합성' }
  const base = { ...book(), journal: [entry, { ...entry, version: 2 }] }
  const next = { ...book(), journal: [{ ...entry, title: '갈라진 합성' }] }
  expect(ledgerDiff(base, next).find(row => row.pane === 'journal')).toMatchObject({ added: 1, changed: 0, removed: 0 })
  expect(ledgerDiff(base, { ...next, journal: [] }).find(row => row.pane === 'journal')).toMatchObject({ added: 0, changed: 0, removed: 0 })
})
