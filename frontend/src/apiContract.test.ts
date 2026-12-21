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

test('P4 variant, legacy adapter and report contracts reject incomplete nested responses',()=>{
 expect(validResponse('/simulation/jobs/j/variant','POST',{id:'j',state:'completed',input:{version:2},result:{diagnostics:{}}})).toBe(false)
 expect(validResponse('/simulation/legacy-preview','POST',{mapping_version:2,execution_engine_version:2,note:'보존',cells:[{label:'자유 이름',asset_class:'custom_sleeve',initial_krw:100}]})).toBe(true)
 expect(validResponse('/simulation/legacy-preview','POST',{mapping_version:2,execution_engine_version:2,note:'보존',cells:[null]})).toBe(false)
 expect(validResponse('/simulation/legacy-replay','POST',null)).toBe(false)
})

test('P5 reports and settings reject malformed nested responses before display',()=>{
 expect(validResponse('/review/report','GET',{rules:[null]})).toBe(false)
 expect(validResponse('/review/settings','GET',{revision:null,settings:{security_ids:null}})).toBe(false)
 expect(validResponse('/snapshots','GET',{entries:[null],latest_count:1,max_entries:120,suggestion:'확인',empty_reason:null})).toBe(false)
})

test('transaction contracts reject malformed opening and history data before rendering',()=>{
 expect(validResponse('/transactions','GET',{revision:null,ledger_revision:'l',plan:{version:1,trades:[null]},result:null})).toBe(false)
 expect(validResponse('/transactions/preview','POST',{plan:{version:1},result:{positions:[null]},digest:'a'})).toBe(false)
 expect(validResponse('/transactions/options','GET',{ledger_revision:'l',workspace:blank(),cash_asset_ids:[null],tax_slots:[]})).toBe(false)
 expect(validResponse('/transactions/assets/a','GET',{asset:null,trades:[],journals:[],note:'합성'})).toBe(false)
})

test('budget response guards reject malformed records and missing ratio/amount fields',()=>{
 expect(validResponse('/budgets','GET',{revision:null,ledger_revision:null,transaction_revision:null,plan:{version:1,categories:[null]},analysis:null,pruned_count:0})).toBe(false)
 expect(validResponse('/budgets/options','GET',{ledger_revision:null,transaction_revision:null,buckets:[],transactions:[{id:'t',day:'2026-11-01',kind:'buy',amounts_krw:{saving:null}}],csv_headers:[],budget_csv_headers:[],csv_template:'',budget_csv_template:'',notice:'합성'})).toBe(false)
 expect(validResponse('/budgets/preview','POST',{plan:{version:1},analysis:{months:[null]},digest:'a'})).toBe(false)
})

test('hidden shared response guards reject monetary fields, free-form labels and unselected scope payloads',()=>{
 const base={id:'s',mode:'snapshot',scopes:['buckets'],hide_amounts:true,generated_at:'2026-12-21',expires_at:'2026-12-25',notice:'일반 정보',payload:{as_of:'2026-12-20',valuation_status:'complete',buckets:[{label:'버킷 1',progress:.5}]}}
 expect(validResponse('/shares/open','POST',base)).toBe(true)
 expect(validResponse('/shares/open','POST',{...base,payload:{...base.payload,buckets:[{label:'버킷 1',progress:.5,target_krw:123}]}})).toBe(false)
 expect(validResponse('/shares/open','POST',{...base,payload:{...base.payload,buckets:[{label:'합성 9억원',progress:.5}]}})).toBe(false)
 expect(validResponse('/shares/open','POST',{...base,payload:{...base.payload,review:[]}})).toBe(false)
 expect(validResponse('/audit','GET',{events:[{id:'a',kind:'login',outcome:'accepted',share_id:null,created_at:'2026-12-21',memo:'합성 이름'}],max_entries:1000,retention_days:365,note:'합성'})).toBe(false)
})
