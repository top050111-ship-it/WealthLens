// Runtime shape checks shared by the UI and actual served-response contract test.
const object = (value: unknown): value is Record<string, unknown> => Boolean(value && typeof value === 'object' && !Array.isArray(value))
const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)
const nullableNumber = (value: unknown) => value === null || finite(value)
const summary = (value: unknown) => object(value) && finite(value.known_assets_krw) && finite(value.total_debt_krw) && nullableNumber(value.net_worth_krw) && nullableNumber(value.cash_months) && Array.isArray(value.missing_valuations) && object(value.valued_by_type_krw) && Object.values(value.valued_by_type_krw).every(finite) && ['buckets', 'concentrated', 'deposit_maturities'].every(key => Array.isArray(value[key])) && typeof value.concentration_applicable === 'boolean'
const workbook = (value: unknown) => object(value) && value.version === 1 && typeof value.as_of === 'string' && ['accounts', 'assets', 'buckets', 'liabilities', 'deposits', 'journal'].every(key => Array.isArray(value[key]))
const saved = (value: unknown) => object(value) && (value.revision === null || typeof value.revision === 'string') && (value.workspace === null || workbook(value.workspace)) && (value.summary === null || summary(value.summary))
const result = (value: unknown) => object(value) && finite(value.version) && finite(value.seed) && finite(value.paths) && value.paths > 0 && finite(value.fully_funded_paths) && object(value.goal) && ['month', 'target_krw', 'reached_paths', 'p50'].every(key => finite((value.goal as Record<string, unknown>)[key])) && Array.isArray(value.distribution) && value.distribution.every(row => object(row) && ['year', 'p10', 'p25', 'p50', 'p75', 'p90'].every(key => finite(row[key])))
const job = (value: unknown) => object(value) && typeof value.id === 'string' && ['queued', 'running', 'completed', 'failed', 'cancelled'].includes(String(value.state)) && typeof value.submitted_at === 'string' && object(value.input) && Array.isArray(value.input.assets) && (value.result === null || result(value.result))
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
  if (url === '/workspace/validate') return object(value) && workbook(value.workspace) && typeof value.journal_conflict === 'boolean' && ('revision' in value)
  if (url === '/workspace/merge-journal') return object(value) && workbook(value.workspace) && saved(value.current) && Array.isArray(value.forks)
  if (url === '/forecasts') return method === 'GET' ? Array.isArray(value) && value.every(row => object(row) && typeof row.id === 'string' && typeof row.submitted_at === 'string' && typeof row.state === 'string') : job(value)
  if (url.startsWith('/forecasts/')) return job(value)
  if (url === '/tax/rules') return object(value) && typeof value.status === 'string' && Array.isArray(value.years) && Array.isArray(value.rules) && Array.isArray(value.future_verified_years) && typeof value.rejected_count === 'number'
  if (url === '/tax/evaluate') return object(value) && (value.status === 'needs_rule' && finite(value.year) || value.status === 'estimated' && object(value.rule) && ['id', 'version', 'verified_at', 'official_source', 'legal_basis'].every(key => typeof (value.rule as Record<string, unknown>)[key] === 'string') && finite(value.remaining_contribution_krw))
  return true
}
