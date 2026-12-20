// Runtime shape checks shared by the UI and actual served-response contract test.
const object = (value: unknown): value is Record<string, unknown> => Boolean(value && typeof value === 'object' && !Array.isArray(value))
const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)
const nullableNumber = (value: unknown) => value === null || finite(value)
const summary = (value: unknown) => object(value) && finite(value.known_assets_krw) && finite(value.total_debt_krw) && nullableNumber(value.net_worth_krw) && nullableNumber(value.cash_months) && array(value.missing_valuations, string) && object(value.valued_by_type_krw) && Object.values(value.valued_by_type_krw).every(finite) && array(value.buckets, row => named(row) && finite(row.valued_krw) && nullableNumber(row.progress) && string(row.due) && typeof row.past_due === 'boolean') && array(value.concentrated, row => named(row) && finite(row.ratio)) && array(value.deposit_maturities, row => object(row) && strings(row, ['id', 'maturity']) && numbers(row, ['gross_krw', 'interest_krw']) && nullableNumber(row.net_krw)) && optional(value, 'next_debt_payments', rows => array(rows, row => named(row) && nullableString(row.maturity) && numbers(row, ['interest_krw', 'principal_paid_krw', 'balance_after_krw']) && typeof row.negative_amortization === 'boolean' && typeof row.past_due === 'boolean')) && typeof value.concentration_applicable === 'boolean'
const string = (value: unknown): value is string => typeof value === 'string'
const strings = (row: Record<string, unknown>, keys: string[]) => keys.every(key => string(row[key]))
const numbers = (row: Record<string, unknown>, keys: string[]) => keys.every(key => finite(row[key]))
const array = (value: unknown, check: (row: unknown) => boolean): boolean => Array.isArray(value) && value.every(check)
const optional = (row: Record<string, unknown>, key: string, check: (value: unknown) => boolean) => !(key in row) || check(row[key])
const nullableString = (value: unknown) => value === null || string(value)
const named = (value: unknown): value is Record<string, unknown> => object(value) && strings(value, ['id', 'name'])
const account = (value: unknown) => named(value) && strings(value, ['institution', 'type', 'opened']) && optional(value, 'maturity', nullableString) && optional(value, 'isa_variant', nullableString)
const asset = (value: unknown) => named(value) && strings(value, ['account_id', 'type', 'currency', 'valuation_date']) && finite(value.minor_value) && optional(value, 'bucket_id', nullableString) && optional(value, 'csv_code', nullableString) && optional(value, 'quote', row => row === null || object(row) && strings(row, ['krw_per_usd', 'as_of', 'source']))
const bucket = (value: unknown) => named(value) && finite(value.target_krw) && string(value.due)
const liability = (value: unknown) => named(value) && numbers(value, ['balance_krw', 'annual_rate_bps', 'monthly_payment_krw']) && optional(value, 'maturity', nullableString)
const deposit = (value: unknown) => object(value) && strings(value, ['asset_id', 'opens', 'matures']) && numbers(value, ['annual_rate_bps', 'monthly_contribution_krw']) && typeof value.opening_contribution_included === 'boolean' && nullableNumber(value.interest_tax_bps)
const journal = (value: unknown) => object(value) && strings(value, ['id', 'title', 'hypothesis', 'revisit_condition', 'as_of', 'conclusion']) && finite(value.version) && optional(value, 'evidence', nullableString) && optional(value, 'restored_from', nullableString)
const workbook = (value: unknown) => object(value) && value.version === 1 && string(value.as_of) && nullableNumber(value.spending_krw) && nullableNumber(value.concentration_bps) && array(value.accounts, account) && array(value.assets, asset) && array(value.buckets, bucket) && array(value.liabilities, liability) && array(value.deposits, deposit) && array(value.journal, journal)
const saved = (value: unknown) => object(value) && (value.revision === null || typeof value.revision === 'string') && (value.workspace === null || workbook(value.workspace)) && (value.summary === null || summary(value.summary))
const result = (value: unknown) => object(value) && finite(value.version) && finite(value.seed) && finite(value.paths) && value.paths > 0 && finite(value.fully_funded_paths) && object(value.goal) && ['month', 'target_krw', 'reached_paths', 'p50'].every(key => finite((value.goal as Record<string, unknown>)[key])) && Array.isArray(value.distribution) && value.distribution.every(row => object(row) && ['year', 'p10', 'p25', 'p50', 'p75', 'p90'].every(key => finite(row[key])))
const job = (value: unknown) => object(value) && typeof value.id === 'string' && ['queued', 'running', 'completed', 'failed', 'cancelled'].includes(String(value.state)) && typeof value.submitted_at === 'string' && object(value.input) && array(value.input.assets, row => object(row) && string(row.label) && numbers(row, ['initial_krw', 'monthly_saving_krw', 'annual_return_bps', 'annual_volatility_bps'])) && optional(value.input, 'correlations_bps', rows => array(rows, row => array(row, finite))) && optional(value.input, 'cashflows', rows => array(rows, row => object(row) && string(row.label) && numbers(row, ['starts', 'ends', 'amount_krw']) && optional(row, 'allocation_bps', v => v === null || array(v, finite)))) && (value.result === null || result(value.result))
export function validResponse(url: string, method: string, value: unknown): boolean {
  if (method === 'DELETE' || url === '/auth/logout' || url === '/auth/password') return value === undefined
  if (url === '/auth/session') return object(value) && typeof value.email === 'string' && typeof value.owner_id === 'string' && typeof value.expires_at === 'string' && Number.isFinite(Date.parse(value.expires_at))
  if (['/auth/login', '/auth/activate', '/auth/reset'].includes(url)) return object(value) && typeof value.email === 'string'
  if (url === '/auth/sessions') return Array.isArray(value) && value.every(row => object(row) && typeof row.id === 'string' && typeof row.current === 'boolean' && typeof row.expires_at === 'string' && typeof row.created_at === 'string')
  if (url === '/workspace') return saved(value)
  if (url === '/workspace/restore') return saved(value)
  if (url === '/workspace/raw') return object(value) && typeof value.revision === 'string' && object(value.workspace)
  if (url === '/workspace/history') return object(value) && finite(value.max_entries) && finite(value.retention_days) &&
    (value.current === null || object(value.current) && typeof value.current.revision === 'string' && typeof value.current.supported === 'boolean' && typeof value.current.readable === 'boolean') &&
    Array.isArray(value.entries) && value.entries.every(row => object(row) && ['revision', 'saved_at', 'archived_at', 'document_hash'].every(key => typeof row[key] === 'string') && typeof row.schema_valid === 'boolean')
  if (url === '/workspace/export') return object(value) && workbook(value.workspace)
  if (url === '/workspace/validate') return object(value) && workbook(value.workspace) && typeof value.journal_conflict === 'boolean' && (value.revision === null || string(value.revision))
  if (url === '/workspace/merge-journal') return object(value) && workbook(value.workspace) && saved(value.current) && array(value.forks, row => object(row) && strings(row, ['source_id', 'restored_id']))
  if (url === '/forecasts') return method === 'GET' ? Array.isArray(value) && value.every(row => object(row) && typeof row.id === 'string' && typeof row.submitted_at === 'string' && typeof row.state === 'string') : job(value)
  if (url.startsWith('/forecasts/')) return job(value)
  if (url === '/tax/rules') return object(value) && typeof value.status === 'string' && array(value.years, finite) && array(value.rules, row => object(row) && strings(row, ['kind', 'version']) && finite(row.year)) && array(value.future_verified_years, finite) && typeof value.rejected_count === 'number'
  if (url === '/tax/evaluate') return object(value) && (value.status === 'needs_rule' && finite(value.year) || value.status === 'estimated' && object(value.rule) && ['id', 'version', 'verified_at', 'official_source', 'legal_basis'].every(key => typeof (value.rule as Record<string, unknown>)[key] === 'string') && finite(value.remaining_contribution_krw))
  return true
}
