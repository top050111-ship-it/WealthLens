import { expect, test } from 'vitest'
import { validResponse } from './apiContract'

const blank = () => ({ version: 1, as_of: '2026-12-20', spending_krw: null, concentration_bps: null,
  accounts: [], assets: [], buckets: [], liabilities: [], deposits: [], journal: [] })
test.each(['accounts', 'assets', 'buckets', 'liabilities', 'deposits', 'journal'])('rejects null and mismatched %s elements in every ledger response', pane => {
  for (const row of [null, 42, { id: 42 }, { id: 'synthetic', name: ['bad'] }]) {
    const workspace = { ...blank(), [pane]: [row] }
    expect(validResponse('/workspace', 'GET', { revision: 'r', workspace, summary: null })).toBe(false)
    expect(validResponse('/workspace/validate', 'POST', { workspace, revision: 'r', journal_conflict: false })).toBe(false)
    expect(validResponse('/workspace/export', 'POST', { workspace })).toBe(false)
  }
})
test('validates nested quotes, forecast matrices and catalog rows before rendering', () => {
  const workspace = { ...blank(), assets: [{ id: 'a', name: '합성', account_id: 'account', type: 'equity', currency: 'USD', valuation_date: '2026-12-20', minor_value: 1, quote: { krw_per_usd: [], as_of: '2026-12-20', source: 'https://example.org' } }] }
  expect(validResponse('/workspace', 'GET', { revision: 'r', workspace, summary: null })).toBe(false)
  const job = { id: 'j', state: 'queued', submitted_at: '2026-12-20', result: null, input: { assets: [], correlations_bps: [[null]] } }
  expect(validResponse('/forecasts/j', 'GET', job)).toBe(false)
  expect(validResponse('/tax/rules', 'GET', { status: 'available', years: [2026], future_verified_years: [], rejected_count: 0, rules: [null] })).toBe(false)
})

test('spending responses reject incomplete UI state while raw future exports remain recoverable', () => {
  expect(validResponse('/spending-plan', 'GET', {revision:'r',plan:{version:1}})).toBe(false)
  expect(validResponse('/spending-plan/preview', 'POST', {plan:{version:1},analysis:{scenarios:[]}})).toBe(false)
  expect(validResponse('/spending-plan/options', 'GET', {income_revision:'r',workspace_revision:null,household:{},proposals:[]})).toBe(false)
  expect(validResponse('/spending-plan/export', 'GET', {revision:'r',plan:{version:2,opaque:'synthetic'},metadata:{schema_version:2}})).toBe(true)
})
