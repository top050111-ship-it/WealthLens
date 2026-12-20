// Synthetic v1 maximum-cardinality fixture. See backend/tests/max_ledger.py for the byte-bound proof.
export function maximalWorkbook(character = '한') {
  const id = (/** @type {number} */ n) => `00000000-0000-0000-0000-${(n + 1).toString(16).padStart(12, '0')}`
  /** @template T @param {number} count @param {(index: number) => T} make */
  const rows = (count, make) => Array.from({ length: count }, (_, index) => make(index))
  const money = 100_000_000_000, day = '2026-01-01'
  const url = 'https://example.org/' + 'x'.repeat(2083 - 'https://example.org/'.length)
  return {
    version: 1, as_of: '9999-12-31', spending_krw: money, concentration_bps: 10000,
    accounts: rows(100, i => ({ id: id(i), name: character.repeat(120), institution: character.repeat(120),
      type: 'youth_savings', isa_variant: null, opened: day, maturity: '9999-12-31' })),
    buckets: rows(100, i => ({ id: id(i), name: character.repeat(120), target_krw: money, due: '9999-12-31' })),
    assets: rows(200, i => ({ id: id(i), account_id: id(i % 100), bucket_id: id(i % 100), name: character.repeat(120),
      type: i < 100 ? 'deposit' : 'alternative', currency: i < 100 ? 'KRW' : 'USD', minor_value: money, valuation_date: day,
      csv_code: null, quote: i < 100 ? null : { krw_per_usd: '999999.9999', as_of: day, source: url } })),
    liabilities: rows(100, i => ({ id: id(i), name: character.repeat(120), balance_krw: money, annual_rate_bps: 10000,
      monthly_payment_krw: money, maturity: '9999-12-31' })),
    deposits: rows(100, i => ({ asset_id: id(i), opens: day, matures: '2027-01-01', opening_contribution_included: false, annual_rate_bps: 10000,
      monthly_contribution_krw: money, interest_tax_bps: 10000 })),
    journal: rows(500, i => ({ id: id(i), restored_from: null, version: 1, title: character.repeat(120), hypothesis: character.repeat(2000),
      revisit_condition: character.repeat(2000), evidence: url, as_of: '9999-12-31', conclusion: 'insufficient' })),
  }
}
