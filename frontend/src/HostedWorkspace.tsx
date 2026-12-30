// WealthLens upstream: @top050111-ship-it · WL-ORIGIN-TOP050111-20261222-7F3B9C · AGPL-3.0
import InputGuide from './InputGuide'
import MoneyInput, { moneyFormData } from './MoneyInput'
import {currency,language} from './i18n'
import {displayDate} from './i18n'
import {systemText} from './systemText'
import { localized, localeTag, t as tr } from './i18n'
import HostedSharing from './HostedSharing'
import HostedBudget from './HostedBudget'
import HostedTransactions from './HostedTransactions'
import HostedReview from './HostedReview'
import HostedSnapshots from './HostedSnapshots'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import App from './App'
import { downloadJson } from './download'
import HostedForecast from './HostedForecast'
import HostedTax from './HostedTax'
import HostedSessions from './HostedSessions'
import HostedAdminInvites from './HostedAdminInvites'
import HostedEmailChange from './HostedEmailChange'
import ReauthDialog from './ReauthDialog'
import WorkspaceRecovery from './WorkspaceRecovery'
import V2Editor from './V2Editor'
import HostedIncome from './HostedIncome'
import HostedSpending from './HostedSpending'
import HostedSimulation from './HostedSimulation'
import { api, ApiError, errorMessage } from './hostedApi'
import { csvHeader, decodeLedgerCsv, parseLedgerCsv } from './ledgerCsv'
import { HostedState, sessionExpiredEvent, sessionStarted, useHostedStatus, watchSessionChanges } from './hostedState'
import { csvBytesLimit, decodeLedgerJson, jsonBytes, ledgerBytesLimit, parseLedgerJson, sizeMessage } from './ledgerBackup'

import { csvChange, itemError, journalLimit, ledgerDiff, ledgerPanes as panes, referencedCount, rowKey, workbookError, type Pane, type Quote, type Values, type Workbook } from './ledgerDraft'

type Summary = {
  known_assets_krw: number, total_debt_krw: number, net_worth_krw: number | null, cash_months: number | null
  missing_valuations: string[]
  valued_by_type_krw: Record<string, number>
  buckets: { id: string, name: string, valued_krw: number, progress: number | null, due: string, past_due: boolean }[]
  deposit_maturities: { id: string, maturity: string, gross_krw: number, interest_krw: number, net_krw: number | null }[]
  concentrated: { id: string, name: string, ratio: number }[]
  concentration_applicable: boolean
  next_debt_payments?: { id: string, name: string, maturity: string | null, interest_krw: number, principal_paid_krw: number, balance_after_krw: number, negative_amortization: boolean, interest_only?: boolean, past_due: boolean }[]
}
type Saved = { revision: string | null, workspace: Workbook | null, summary: Summary | null, normalized_legacy_text?: boolean }
type Field = {
  name: string, label: string, type?: 'number' | 'date' | 'url' | 'textarea', optional?: boolean, options?: Options,
}
type Options = [string, string][]
const titles: Record<Pane | 'settings', string> = localized({
  settings: '루트 설정',
  accounts: '계좌', assets: '자산', buckets: '버킷', liabilities: '부채', deposits: '예적금 계약', journal: '가설 저널',
})
const accountTypes: Options = localized([
  ['general', '일반'], ['isa', 'ISA'], ['pension', '연금저축'], ['irp', 'IRP'], ['dc', 'DC'],
  ['youth_savings', '청년도약'], ['housing', '청약'], ['tax_free', '비과세종합저축'],
])
const assetTypes: Options = localized([
  ['cash', '현금성'], ['deposit', '예금성'], ['bond', '채권'], ['equity', '주식'], ['fund', '펀드·ETF'],
  ['pension', '연금'], ['alternative', '대안 자산'], ['property', '부동산'], ['insurance', '보험'],
])
const conclusions: Options = localized([['open', '열림'], ['supported', '확인'], ['refuted', '반박'], ['insufficient', '근거 부족']])
const won = (value: number) => (language()==='en'?currency(value):value.toLocaleString(localeTag()) + tr("원"))
const today = () => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul' }).format(new Date())
const blankWorkbook = (): Workbook => ({
  version: 1, as_of: today(), spending_krw: null, concentration_bps: null,
  accounts: [], assets: [], buckets: [], liabilities: [], deposits: [], journal: [],
})

type Session = { email: string, owner_id: string, expires_at: string, can_issue_invites?: boolean, admin_totp_required?: boolean }

function Login({ done, resume, notice }: { done: (session: Session) => void, resume?: string, notice?: string }) {
  const [mode, setMode] = useState<'login' | 'activate' | 'reset'>('login')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = moneyFormData(event.currentTarget)
    setError('')
    setBusy(true)
    try {
      const login = await api<{ email: string, owner_id: string }>('/auth/' + mode, 'POST', Object.fromEntries(form))
      const next = await api<Session>('/auth/session', 'GET', undefined, login.owner_id)
      if (next.owner_id !== login.owner_id) throw new ApiError(401, "로그인이 필요합니다.")
      await done(next)
    } catch (reason) { setError(errorMessage(reason)) }
    finally { setBusy(false) }
  }
  const modeLabels = { login: tr("로그인"), activate: tr("초대 코드 사용"), reset: tr("복구 코드 사용") }
  return <main className="shell hosted-shell">
    <section className="panel hosted-login">
      <h1>{resume ? tr("세션 만료 · 다시 로그인") : tr("WealthLens 계정")}</h1>
      {resume && <p role="alert">{tr("로그인 세션이 만료됐습니다. 미저장 초안과 원래 화면을 이 창에 보관했습니다. ")}{systemText(resume)}{tr(" 계정으로 다시 로그인하세요. 새로고침하면 초안이 사라집니다.")}</p>}
      {notice && <p role="status">{notice}</p>}
      {!resume && <p><a href="/demo" target="_blank" rel="noreferrer noopener">{tr("합성 데모 체험")}</a></p>}
      {!resume && <div className="segmented">
        {(['login', 'activate', 'reset'] as const).map(item => <button key={item} disabled={busy}
          aria-pressed={item === mode} onClick={() => { setMode(item); setError('') }}>{modeLabels[item]}</button>)}
      </div>}
      <form className="hosted-form" onSubmit={submit} key={mode}>
        {mode === 'login' ? <label>{tr("이메일")}<input name="email" type="email" required autoComplete="username" defaultValue={resume} readOnly={Boolean(resume)} /></label>
          : <label>{tr("일회용 코드")}<input name="code" required autoComplete="one-time-code" minLength={43} maxLength={43} /></label>}
        <label>{tr("계정 암호")}<input type="password" name="password" required maxLength={128}
          minLength={mode === 'login' ? 1 : 12} autoComplete={mode === 'login' ? 'current-password' : 'new-password'} /></label>
        {error && <p className="error" role="alert">{systemText(error)}</p>}
        <button className="primary" disabled={busy}>{modeLabels[mode]}</button>
      </form>
    </section>
  </main>
}

const name: Field = localized({ name: 'name', label: '이름' })
const dateField = (key: string, label: string, optional = false): Field => ({ name: key, label, type: 'date', optional })
const amount = (key: string, label: string, optional = false): Field => ({ name: key, label, type: 'number', optional })
const optionsFrom = (rows: Values[], identifier = 'id'): Options =>
  rows.map(row => [String(row[identifier]), String(row.name ?? row.title)])

function fields(pane: Pane, book: Workbook): Field[] {
  switch (pane) {
    case 'accounts': return [name, { name: 'institution', label: tr("금융기관") },
      { name: 'type', label: tr("계좌 유형"), options: accountTypes }, { name: 'isa_variant', label: tr("확인한 ISA 가입 유형 (해당 시)"), options: [['standard', tr("일반형")], ['reduced', tr("서민형·농어민형")]], optional: true }, dateField('opened', tr("개설일")), dateField('maturity', tr("만기일"), true)]
    case 'assets': return [name, { name: 'account_id', label: tr("계좌"), options: optionsFrom(book.accounts) },
      { name: 'bucket_id', label: tr("버킷"), options: optionsFrom(book.buckets), optional: true },
      { name: 'type', label: tr("자산 유형"), options: assetTypes },
      { name: 'currency', label: tr("평가 통화"), options: [['KRW', 'KRW'], ['USD', 'USD']] },
      amount('minor_value', tr("평가액 (KRW는 원, USD는 센트)")), dateField('valuation_date', tr("평가일")),
      { name: 'fx', label: tr("USD 환율 (1달러당 원화, 선택)"), optional: true }, dateField('fx_date', tr("환율 기준일"), true),
      { name: 'fx_source', label: tr("환율 출처 URL"), optional: true, type: 'url' }]
    case 'buckets': return [name, amount('target_krw', tr("목표액 (원)")), dateField('due', tr("목표일"))]
    case 'liabilities': return [name, amount('balance_krw', tr("대출 잔액 (원)")),
      amount('annual_rate_bps', tr("약정 연 금리 (bp, 100bp = 1%)")),
      amount('monthly_payment_krw', tr("월 상환액 (원)")), dateField('maturity', tr("만기일"), true)]
    case 'deposits': return [
      { name: 'asset_id', label: tr("기록한 예금성 자산"), options: optionsFrom(book.assets.filter(row => row.type === 'deposit' && row.currency === 'KRW')) },
      dateField('opens', tr("가입일")), dateField('matures', tr("만기일")), { name: 'opening_contribution_included', label: tr("기록 원금의 초회 납입"), options: [['true', tr("이미 원금에 포함 (기본)")], ['false', tr("가입일에 첫 회차 별도 추가")]] }, amount('annual_rate_bps', tr("약정 연 금리 (bp, 100bp = 1%)")),
      amount('monthly_contribution_krw', tr("추가 월 납입액 (정기예금은 0원)")), amount('interest_tax_bps', tr("직접 확인한 이자 과세율 (bp)"), true),
    ]
    case 'journal': return [{ name: 'title', label: tr("제목") }, { name: 'hypothesis', label: tr("가설"), type: 'textarea' },
      { name: 'revisit_condition', label: tr("재검토 조건"), type: 'textarea' }, dateField('as_of', tr("관측일")),
      { name: 'evidence', label: tr("근거 URL"), type: 'url', optional: true },
      { name: 'conclusion', label: tr("판단"), options: conclusions }]
  }
}

function SummaryView({ summary }: { summary: Summary }) {
  return <section className="panel hosted-panel">
    <h2>{tr("저장한 장부 요약")}</h2>
    <div className="hosted-metrics">
      <div>{tr("확인된 자산")}<strong>{won(summary.known_assets_krw)}</strong></div>
      <div>{tr("부채")}<strong>{won(summary.total_debt_krw)}</strong></div>
      <div>{tr("순자산")}<strong>{summary.net_worth_krw === null ? tr("환율 확인 필요") : won(summary.net_worth_krw)}</strong></div>
      <div>{tr("현금으로 충당 가능한 기간")}<strong>{summary.cash_months === null ? tr("입력 필요") : summary.cash_months.toFixed(1) + tr("개월")}</strong></div>
    </div>
    {summary.missing_valuations.length > 0 && <p>{tr("달러 자산 ")}{summary.missing_valuations.length}{tr("개의 환율이 필요합니다.")}</p>}
    {Object.entries(summary.valued_by_type_krw).map(([key, value]) => <p key={key}>
      {assetTypes.find(([type]) => key === type)?.[1] ?? key} · {won(value)}
    </p>)}
    {summary.buckets.length > 0 && <><h3>{tr("목표 달성률")}</h3>{summary.buckets.map(bucket => <p key={bucket.id}>
      {bucket.name} · {bucket.progress === null ? tr("평가·목표액 확인 필요") : (100 * bucket.progress).toFixed(1) + '%'}
      {' · '}{displayDate(bucket.due)}{bucket.past_due && tr(" · 목표일 경과")}
    </p>)}</>}
    {summary.concentration_applicable && <p>{summary.concentrated.length
      ? summary.concentrated.map(row => `${row.name} ${(row.ratio * 100).toFixed(1)}%`).join(' · ') + tr(" 순자산 대비 집중도 기준 초과")
      : tr("설정한 집중도 기준을 초과한 종목이 없습니다.")}</p>}
    {summary.next_debt_payments?.map(debt => <p key={debt.id} role={debt.negative_amortization || debt.interest_only || debt.past_due ? 'status' : undefined}>
      {debt.name}{tr(" · 다음 이자 ")}{won(debt.interest_krw)}{tr(" · 원금 상환 ")}{won(debt.principal_paid_krw)}{tr(" · 상환 후 잔액 ")}{won(debt.balance_after_krw)}
      {debt.negative_amortization && tr(" · 역상각: 상환액이 이자보다 적습니다.")}{debt.past_due && tr(" · 부채 만기일이 지났습니다.")}
      {debt.interest_only && tr(" · 이자만 상환하여 원금이 줄지 않습니다.")}
    </p>)}
    {summary.deposit_maturities.length > 0 && <><h3>{tr("예적금 예상 만기")}</h3>{summary.deposit_maturities.map(deposit => <p key={deposit.id}>
      {displayDate(deposit.maturity)}{tr(" · 예상 이자 ")}{won(deposit.interest_krw)}{tr(" · 세전 ")}{won(deposit.gross_krw)} · {deposit.net_krw === null ? tr("과세율 입력 필요") : tr("세후 ") + won(deposit.net_krw)}
    </p>)}</>}
  </section>
}

function BookEditor({ book, change, formChanged, formDirty, published = [], errors = [] }: { book: Workbook, change: (book: Workbook) => void, formChanged: (dirty: boolean) => void, formDirty: boolean, published?: Values[], errors?: { path: (string | number)[], reason: string }[] }) {
  const [pane, setPane] = useState<Pane>('accounts')
  const [editing, setEditing] = useState('new')
  const [formEpoch, setFormEpoch] = useState(0)
  const [formError, setFormError] = useState('')
  const formFeedback = useRef<HTMLParagraphElement>(null)
  useEffect(() => { if (formError) { formFeedback.current?.focus(); formFeedback.current?.scrollIntoView?.({ block: 'center' }) } }, [formError])
  const fieldList = fields(pane, book)
  const row = book[pane].find(item => rowKey(pane, item) === editing)
  const quote = typeof row?.quote === 'object' ? row.quote : null
  const quoteFields: Record<string, string | undefined> = { fx: quote?.krw_per_usd, fx_date: quote?.as_of, fx_source: quote?.source }
  const available = fieldList.every(field => field.optional || !field.options || field.options.length > 0)
  function discardForm() {
    if (formDirty && !window.confirm(tr("편집 중인 항목의 입력을 버릴까요?"))) return false
    formChanged(false)
    setFormError('')
    setFormEpoch(epoch => epoch + 1)
    return true
  }
  function commit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = moneyFormData(event.currentTarget)
    const item: Values = { ...row }
    for (const field of fieldList) {
      const value = String(form.get(field.name) ?? '')
      if (!['fx', 'fx_date', 'fx_source'].includes(field.name)) {
        item[field.name] = field.name === 'opening_contribution_included' ? value === 'true' : value === '' ? null : field.type === 'number' ? Number(value) : value.trim()
      }
    }
    if (pane !== 'deposits') item.id ??= crypto.randomUUID()
    if (pane === 'assets') {
      const rate = String(form.get('fx')).trim()
      item.quote = rate ? { krw_per_usd: rate, as_of: String(form.get('fx_date')), source: String(form.get('fx_source')) } : null
    }
    if (pane === 'journal') item.version = Number(row?.version ?? 0) + 1
    const fx = ['fx', 'fx_date', 'fx_source'].map(key => String(form.get(key) ?? '').trim())
    if (pane === 'assets' && fx.some(Boolean) && (!fx.every(Boolean) || !Number.isFinite(Number(fx[0])) || Number(fx[0]) <= 0 || Number(fx[0]) > 999999.9999 || !/^\d+(\.\d{1,4})?$/.test(fx[0]))) return setFormError(tr("quote: 환율·기준일·출처를 모두 입력하고 환율 범위와 소수 4자리를 확인하세요."))
    const message = itemError(book, pane, item, row)
    if (message) return setFormError(message)
    setFormError('')
    const next = [...book[pane]]
    if (row && pane !== 'journal') next[next.indexOf(row)] = item
    else next.push(item)
    change({ ...book, [pane]: next })
    setEditing('new')
    setFormEpoch(epoch => epoch + 1)
    formChanged(false)
    event.currentTarget.reset()
  }
  return <section className="panel hosted-panel">
    <h2>{tr("장부 항목")}</h2>
    {pane === 'deposits' && <p>{tr("원금에는 초회 납입이 포함된 것이 기본입니다. 가입일 평가에서만 별도 초회 추가를 선택할 수 있습니다. 만기일 평가액은 이미 받은 잔액으로 취급하여 이자를 다시 더하지 않습니다.")}</p>}
    {formError && <p ref={formFeedback} tabIndex={-1} role="alert" className="error">{systemText(formError)}</p>}
    {pane === 'journal' && <p role="status">{tr("저널 잔여 ")}{journalLimit - book.journal.length}/{journalLimit}{tr("개")}{book.journal.length >= journalLimit - 50 && tr(" · 한도에 가깝습니다. 미저장 초안 기록을 정리하세요.")}</p>}
    <label className="hosted-select">{tr("항목 종류")}<select aria-label={tr("항목 종류")} value={pane} onChange={event => { if (discardForm()) { setPane(event.target.value as Pane); setEditing('new') } }}>
      {panes.map(key => <option key={key} value={key}>{titles[key]}</option>)}
    </select></label>
    <ul className="hosted-records">{book[pane].map((item, index) => {
      const latest = !book[pane].slice(index + 1).some(other => other.id === item.id)
      return <li key={rowKey(pane, item)} className={errors.some(error => error.path.includes(pane) && error.path.includes(index)) ? 'invalid-row' : ''}>
        <strong>{String(item.name ?? item.title ?? book.assets.find(asset => asset.id === item.asset_id)?.name ?? '')}
          {pane === 'journal' && ` · v${item.version}${item.restored_from ? tr(" · 복원 분기") : ''}`}</strong>
        <div className="row-actions">
          {(pane !== 'journal' || latest) && <button onClick={() => { if (discardForm()) setEditing(rowKey(pane, item)) }}>{pane === 'journal' ? tr("후속 기록") : tr("수정")}</button>}
          {(pane !== 'journal' || (latest && !published.some(row => rowKey(pane, row) === rowKey(pane, item)))) && <button onClick={() => {
            const references = referencedCount(book, pane, item)
            if (references) return setFormError(tr("연결된 항목 {0}개가 있어 제거할 수 없습니다. 연결을 먼저 해제하세요.", references))
            if (!discardForm()) return
            change({ ...book, [pane]: book[pane].filter((_, position) => position !== index) })
            setEditing('new')
          }}>{tr("제거")}</button>}
        </div>
      </li>
    })}</ul>
    {available ? <form className="hosted-form" key={pane + editing + ':' + formEpoch} onSubmit={commit} onChange={() => formChanged(true)}>
      {fieldList.map(field => {
        const value = quoteFields[field.name] ?? row?.[field.name]
        const fallback = field.name === 'opening_contribution_included' ? 'true' : field.type === 'date' && !field.optional ? book.as_of : field.name === 'monthly_contribution_krw' ? 0 : ''
        const initial = (value ?? fallback).toString()
        const invalid = errors.some(error => error.path.includes(pane) && error.path.includes(book[pane].indexOf(row!)) && error.path.includes(field.name))
        return <label key={field.name}>{field.label}{field.options ? <select aria-invalid={invalid} name={field.name} aria-label={field.label} defaultValue={initial}
          required={!field.optional}>
          <option value="">{field.optional ? tr("해당 없음") : tr("선택")}</option>
          {field.options.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select> : field.type === 'textarea' ? <textarea aria-invalid={invalid} name={field.name} defaultValue={initial} required maxLength={2000} />
          : <MoneyInput grouped={(field.type==='number'&&!field.name.endsWith('_bps'))||field.name==='fx'} aria-invalid={invalid} name={field.name} type={field.type ?? 'text'} defaultValue={initial} required={!field.optional}
            min={field.type === 'number' ? 0 : undefined} max={field.type === 'number' ? (field.name.endsWith('_bps') ? 10000 : 100_000_000_000) : undefined} step={field.name==='fx'?'any':undefined} maxLength={field.type === 'url' ? 2048 : 120} />}</label>
      })}
      <button className="outlined">{row ? tr("초안에 수정 반영") : tr("초안에 추가")}</button>
      <button type="reset" onClick={event => { if (discardForm()) setEditing('new'); else event.preventDefault() }}>{tr("편집 취소")}</button>
    </form> : <p>{tr("먼저 연결할 계좌 또는 예금성 자산을 입력하세요.")}</p>}
  </section>
}

function Ledger({ active }: { active: boolean }) {
  const [saved, setSaved] = useState<Saved>()
  const [book, setBook] = useState<Workbook>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [previewNotice, setPreviewNotice] = useState('')
  const [importAccount, setImportAccount] = useState('')
  const [exporting, setExporting] = useState<'saved'|'draft'>()
  const [replaceCsv, setReplaceCsv] = useState(false)
  const [conflict, setConflict] = useState<Saved>()
  const [fieldErrors, setFieldErrors] = useState<{ path: (string | number)[], reason: string }[]>([])
  const feedback = useRef<HTMLParagraphElement>(null)
  const [imported, setImported] = useState<Values[]>()
  const [restored, setRestored] = useState<Workbook>()
  const [undoBook, setUndoBook] = useState<Workbook>()
  const [undoKind, setUndoKind] = useState<'JSON' | 'CSV'>('JSON')
  const [migrationReport, setMigrationReport] = useState<{ confirmed: number, inferred: number, needs_review: number, defaults: string, losses: string[], net_worth_delta_krw: number | null }>()
  const [journalConflict, setJournalConflict] = useState(false)
  const [baseline, setBaseline] = useState('')
  const [formDirty, setFormDirty] = useState(false)
  const [editorKey, setEditorKey] = useState(0)
  const dirty = Boolean(book && JSON.stringify(book) !== baseline) || formDirty
  const notify = useHostedStatus('ledger', dirty, busy)
  const requestBytes = book && saved ? jsonBytes({ revision: saved.revision, workspace: book }) : 0
  const oversized = requestBytes > ledgerBytesLimit
  const rootError = book ? workbookError(book) : ''

  function invalidatePreviews() {
    setMigrationReport(undefined)
    if (restored || imported) setPreviewNotice(tr("입력 변경됨 · 파일 미리보기를 취소했습니다. 파일을 다시 선택해 검증하세요."))
    setRestored(undefined); setImported(undefined)
  }
  function changeBook(value: Workbook) { invalidatePreviews(); setFieldErrors([]); setBook(value) }


  function failure(reason: unknown) {
    setError(errorMessage(reason))
    setFieldErrors(reason instanceof ApiError ? reason.errors : [])
  }
  useEffect(() => {
    if (active && (error || notice)) { feedback.current?.focus(); feedback.current?.scrollIntoView?.({ block: 'center' }) }
  }, [active, error, notice])

  async function read() {
    setBusy(true)
    setError('')
    try {
      const next = await api<Saved>('/workspace')
      setSaved(next)
      const value = next.workspace ?? blankWorkbook()
      setBook(value)
      setBaseline(JSON.stringify(value))
      setFormDirty(false)
      setEditorKey(key => key + 1)
      setUndoBook(undefined)
      setPreviewNotice('')
      setRestored(undefined)
      setImported(undefined)
      setConflict(undefined)
      setFieldErrors([])
      setNotice(next.normalized_legacy_text ? tr("기존 저장본의 제어문자를 공백으로 정규화했습니다. 서버 원본은 복구 기록에서 내려받을 수 있습니다. 저장하면 정규화한 문서가 반영됩니다.") : '')
    } catch (reason) { failure(reason) }
    finally { setBusy(false) }
  }
  useEffect(() => { if (active && !book) void read() }, [active])

  useEffect(() => {
    const copy = (event: Event) => {
      const next = structuredClone((event as CustomEvent<Workbook>).detail)
      if ((dirty || book?.assets.length || book?.accounts.length) && !window.confirm(tr("현재 장부 초안을 간편 입력 초안으로 바꿀까요? 서버 원본은 저장 전까지 유지됩니다."))) return
      if (saved?.workspace?.journal.length) next.journal = structuredClone(saved.workspace.journal)
      changeBook(next); setFormDirty(false); setEditorKey(key => key + 1)
      setNotice(tr("간편 입력을 장부 초안에 복사했습니다. 장부 저장 전에는 서버에 반영되지 않습니다."))
    }
    window.addEventListener('wealthlens:copy-ledger-draft', copy)
    return () => window.removeEventListener('wealthlens:copy-ledger-draft', copy)
  }, [dirty, saved, book])

  async function save() {
    if (!book || !saved || formDirty || oversized || rootError) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const next = await api<Saved>('/workspace', 'PUT', { revision: saved.revision, workspace: book })
      setSaved(next)
      setBook(next.workspace!)
      setBaseline(JSON.stringify(next.workspace))
      setConflict(undefined)
      setFieldErrors([])
      window.dispatchEvent(new Event('wealthlens:workspace-saved'))
      setNotice(tr("장부를 저장했습니다."))
      setPreviewNotice('')
      setUndoBook(undefined)
    } catch (reason) {
      failure(reason)
      if (reason instanceof ApiError && reason.status === 409) {
        try { setConflict(await api<Saved>('/workspace')) } catch (next) { failure(next) }
      }
    }
    finally { setBusy(false) }
  }

  async function selectFile(file: File | undefined, format: 'csv' | 'json') {
    if (!file || !book) return
    if (format === 'csv' && book.version === 2) return setError(tr("v2 장부는 CSV 편집을 지원하지 않습니다. JSON 백업을 사용하세요."))
    setError('')
    setNotice('')
    setPreviewNotice('')
    setRestored(undefined)
    setMigrationReport(undefined)
    setImported(undefined)
    setBusy(true)
    try {
      const limit = format === 'json' ? ledgerBytesLimit : csvBytesLimit
      if (file.size > limit) throw new Error(tr("파일이 너무 큽니다. ") + sizeMessage(file.size, limit))
      const bytes = await file.arrayBuffer()
      const text = format === 'csv' ? decodeLedgerCsv(bytes) : decodeLedgerJson(bytes)
      if (format === 'csv') {
        if (!book.accounts.some(row => row.id === importAccount)) throw new Error(tr("먼저 가져올 계좌를 선택하세요."))
        setImported(await parseLedgerCsv(text, importAccount, book.as_of))
      } else {
        const decoded = parseLedgerJson(text)
        const backup = decoded && typeof decoded === 'object' && 'metadata' in decoded && 'workspace' in decoded ? decoded.workspace : decoded
        const payload = { revision: saved?.revision ?? null, workspace: backup }
        if (jsonBytes(payload) > ledgerBytesLimit) throw new Error(tr("검증 요청이 너무 큽니다. ") + sizeMessage(jsonBytes(payload), ledgerBytesLimit))
        const validation = await api<{ workspace: Workbook, journal_conflict: boolean, revision: string | null }>('/workspace/validate', 'POST', payload)
        setRestored(validation.workspace)
        setJournalConflict(validation.journal_conflict)
        if (validation.revision !== saved?.revision) setError(tr("다른 창에서 저장본이 변경됐습니다. 저장 시 리비전 충돌이 발생할 수 있습니다."))
      }
    } catch (reason) {
      setError(reason instanceof SyntaxError ? tr("장부 JSON 파일을 읽을 수 없습니다.") :
        reason instanceof Error ? reason.message : tr("가져올 파일을 확인하세요."))
    } finally { setBusy(false) }
  }

  async function applyDraft(draft: Workbook, merge: boolean) {
    if (!book || !saved) return
    setBusy(true); setError('')
    try {
      let next = draft
      if (merge) {
        const result = await api<{ workspace: Workbook, current: Saved, forks: { source_id: string, restored_id: string }[] }>('/workspace/merge-journal', 'POST', { revision: saved.revision, workspace: draft })
        next = result.workspace
        setSaved(result.current); setBaseline(JSON.stringify(result.current.workspace ?? blankWorkbook()))
        setNotice(tr("기존 저널을 보존하고 복원 분기 {0}개를 병합했습니다. 내용을 확인한 뒤 저장하세요.", result.forks.length))
      }
      setUndoBook(book); setUndoKind('JSON'); setBook(next); setRestored(undefined); setImported(undefined); setImportAccount(''); setEditorKey(key => key + 1); setConflict(undefined)
    } catch (reason) { failure(reason) }
    finally { setBusy(false) }
  }
  async function applyCsv() {
    if (!book || !imported || !saved || book.version === 2) return
    const next = csvChange(book, imported, importAccount, replaceCsv).book
    if (jsonBytes({ revision: saved.revision, workspace: next }) > ledgerBytesLimit) return setError(tr("CSV 적용 후 장부가 저장 크기 상한을 넘습니다."))
    setBusy(true); setError('')
    try {
      const result = await api<{ workspace: Workbook }>('/workspace/validate', 'POST', { revision: saved.revision, workspace: next })
      setUndoBook(book); setUndoKind('CSV'); setBook(result.workspace); setImported(undefined); setEditorKey(key => key + 1)
    } catch (reason) { failure(reason) }
    finally { setBusy(false) }
  }

  return <main className="shell hosted-shell">
    <h1>{tr("내 장부")}</h1>
    {dirty && <p role="status">{tr("장부 · 저장되지 않은 변경이 있습니다.")}{formDirty && tr(" 편집 중인 항목을 초안에 반영하거나 편집을 취소하세요.")}</p>}
    {(error || notice) && <p ref={feedback} tabIndex={-1} className={error ? 'error' : ''} role={error ? 'alert' : 'status'}>{systemText(error || notice)}</p>}
    {rootError && <p role="alert" className="error">{systemText(rootError)}</p>}
    {previewNotice && <p role="status">{systemText(previewNotice)}</p>}
    {saved?.summary && book?.version !== 2 && <SummaryView summary={saved.summary} />}
    {book ? <fieldset className="hosted-book" disabled={busy}>
      {book.version === 2 ? <V2Editor key={editorKey} book={book} change={changeBook} formChanged={setFormDirty}/> : <>
      <div className="panel hosted-panel hosted-settings">
        <label>{tr("기준일")}<input type="date" value={book.as_of} onChange={event => changeBook({ ...book, as_of: event.target.value })} /></label>
        <label>{tr("월 생활비 (원)")}<MoneyInput type="number" min={0} value={book.spending_krw ?? ''}
          onValueChange={raw => changeBook({ ...book, spending_krw: raw ? Number(raw) : null })} /></label>
        <label>{tr("집중 비중 기준 (bp)")}<input type="number" min={0} max={10000} value={book.concentration_bps ?? ''}
          onChange={event => changeBook({ ...book, concentration_bps: event.target.value ? event.target.valueAsNumber : null })} /></label>
      </div>
      <BookEditor key={editorKey} book={book} change={changeBook} formChanged={dirty => { if (dirty) { invalidatePreviews(); setFieldErrors([]) } setFormDirty(dirty) }} formDirty={formDirty} published={saved?.workspace?.journal} errors={fieldErrors} />
      </>}
      <section className="panel hosted-panel">
        <h2>{tr("장부 파일 가져오기")}</h2>
        <p>{tr("JSON 백업은 계정 서버에서 형식과 연결을 검증합니다. 검증은 저장하지 않으며, 초안에 적용한 뒤 장부 저장을 눌러야 계정에 반영됩니다.")}</p>
        <p>{tr("CSV 기대 헤더: ")}{csvHeader}</p>
        {book.version === 2 && <p>{tr("v2 장부의 기존 CSV 편집은 새 필드 보존을 위해 비활성화됩니다. 상세 입력·JSON 백업을 사용하세요.")}</p>}
        <div className="hosted-form">
          <label>{tr("가져올 CSV의 계좌")}<select aria-label={tr("가져올 CSV의 계좌")} value={importAccount} disabled={book.version === 2}
            onChange={event => { invalidatePreviews(); setImportAccount(event.target.value) }}>
            <option value="">{tr("계좌 선택")}</option>
            {optionsFrom(book.accounts).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select></label>
          <label>{tr("자산 CSV")}<input type="file" accept=".csv,text/csv" disabled={!importAccount || book.version === 2} onChange={event => {
            const file = event.target.files?.[0]
            event.currentTarget.value = ''
            void selectFile(file, 'csv')
          }} /></label>
          <label>{tr("장부 JSON 백업")}<input type="file" accept=".json,application/json" onChange={event => {
            const file = event.target.files?.[0]
            event.currentTarget.value = ''
            void selectFile(file, 'json')
          }} /></label>
        </div>
        {imported && <div className="row-actions">
          <p>{tr("자산 ")}{imported.length}{tr("행 · 신규 ")}{csvChange(book, imported, importAccount).added}{tr(" · 교체 ")}{csvChange(book, imported, importAccount).replaced}{tr(" · CSV에서 사라진 관리 행 ")}{csvChange(book, imported, importAccount).absent}{tr(" · 환율 제거 ")}{csvChange(book, imported, importAccount).lostQuotes}{tr("개")}</p>
          <ul>{imported.map(row => <li key={String(row.id)}>{book.assets.some(old => old.id === row.id) ? tr("교체") : tr("신규")} · {String(row.name)} · {String(row.currency)} {Number(row.minor_value).toLocaleString(localeTag())}{tr(" 최소 단위")}</li>)}</ul>
          <ul>{book.assets.filter(row => row.account_id === importAccount && row.csv_code && !imported.some(next => next.id === row.id)).map(row => <li key={String(row.id)}>{tr("사라짐 · ")}{String(row.name)} · {Number(row.minor_value).toLocaleString(localeTag())}{tr(" 최소 단위")}</li>)}</ul>
          <label><input type="checkbox" checked={replaceCsv} onChange={event => setReplaceCsv(event.target.checked)} />{tr("이 계좌의 CSV 관리 자산 전체 교체 (사라진 관리 행 제거)")}</label>
          <p>{tr("기존 버킷·유효한 달러 환율을 유지합니다. CSV 관리 표시가 없는 예전 행은 보존합니다. 제거될 환율과 사라진 행을 확인하세요.")}</p>
          <button className="outlined" disabled={formDirty} onClick={() => {
            void applyCsv()
          }}>{tr("CSV를 초안에 적용")}</button>
          <button onClick={() => setImported(undefined)}>{tr("취소")}</button>
        </div>}
        {(restored?.version ?? book.version) === 1 && <button disabled={busy || formDirty} onClick={async () => {
          setBusy(true); setError('')
          try {
            const value = await api<{ workspace: Workbook, report: NonNullable<typeof migrationReport> }>('/workspace/migrate', 'POST', { revision: saved?.revision ?? null, workspace: restored ?? book })
            setRestored(value.workspace); setMigrationReport(value.report)
          } catch (reason) { failure(reason) } finally { setBusy(false) }
        }}>{tr("v2 변환 미리보기")}</button>}
        {migrationReport && restored?.version === 2 && <div role="status"><p>{tr("v1 → v2 · 자동 확정 ")}{migrationReport.confirmed}{tr(" · 추정 ")}{migrationReport.inferred}{tr(" · 확인 필요 ")}{migrationReport.needs_review}{tr(" · 순자산 차이 ")}{migrationReport.net_worth_delta_krw === null ? tr("환율 확인 필요") : migrationReport.net_worth_delta_krw + tr("원")}{tr(" · 손실 ")}{migrationReport.losses.length}{tr("건")}</p><p>{migrationReport.defaults}</p><p>{tr("저장 전 원본 불변 · 초안 적용 후 저장하면 기존 리비전 확인과 원본 보존 후 전환합니다.")}</p></div>}
        {restored && <div className="row-actions">
          <p>{tr("기준일 ")}{displayDate(restored.as_of)} · {panes.map(pane => tr("{0} {1}개", titles[pane], restored[pane].length)).join(' · ')}{tr(" · 저널 ")}{restored.journal.length ? tr("포함") : tr("없음")}{tr(" · 현재 장부 초안을 교체합니다.")}</p>
          {journalConflict && <p role="alert" className="error">{tr("서버의 기존 저널 이력과 다릅니다. 기존 경로는 409로 거부되므로 적용 시 저장 이력을 보존하고 갈라진 이력을 새 분기로 병합합니다.")}</p>}
          <button className="outlined" disabled={formDirty} onClick={() => {
            if (window.confirm(tr("현재 초안을 백업으로 교체할까요? 기존 저널은 보존하며 분기 기록을 병합합니다."))) void applyDraft(restored, journalConflict)
          }}>{tr("백업을 초안에 적용")}</button>
          <button onClick={() => setRestored(undefined)}>{tr("취소")}</button>
        </div>}
      </section>
      {undoBook && <button className="outlined" disabled={formDirty} onClick={() => {
        if (!window.confirm((undoKind === 'CSV' ? 'CSV' : tr("백업")) + tr(" 적용 전 초안으로 되돌릴까요?"))) return
        setBook(undoBook); setUndoBook(undefined); setEditorKey(key => key + 1); setNotice((undoKind === 'CSV' ? 'CSV' : tr("백업")) + tr(" 적용 전 초안을 복원했습니다."))
      }}>{undoKind === 'CSV' ? tr("CSV 적용 되돌리기") : tr("백업 적용 되돌리기")}</button>}
      <p role={oversized ? 'alert' : undefined} className={oversized ? 'error' : undefined}>{tr("장부 저장 크기 · ")}{sizeMessage(requestBytes, ledgerBytesLimit)}{oversized && tr(" · 허용 크기를 초과하여 저장할 수 없습니다.")}</p>
      {conflict && <section className="panel hosted-panel" aria-label={tr("장부 충돌 복구")}>
        <h2>{tr("최신 저장본과 내 초안의 차이")}</h2>
        <p>{tr("내 초안은 그대로 보존했습니다. 먼저 파일로 내보내고, 최신본 위에 재적용할지 확인하세요. 동일 항목은 내 초안의 값으로 교체합니다.")}</p>
        {conflict.workspace && <>
          <p>{tr("최신본 설정 · 기준일 ")}{displayDate(conflict.workspace.as_of)}{tr(" · 월 생활비 ")}{conflict.workspace.spending_krw === null ? tr("미입력") : won(conflict.workspace.spending_krw)}{tr(" · 집중도 ")}{conflict.workspace.concentration_bps === null ? tr("미입력") : conflict.workspace.concentration_bps + 'bp'}</p>
          <p>{tr("저널 차이는 최신 이력 보존과 분기 복제를 포함한 병합 결과 기준입니다.")}</p>
          <ul>{ledgerDiff(conflict.workspace, book).map(row => <li key={row.pane}>{titles[row.pane]}{tr(" · 신규 ")}{row.added}{tr(" · 변경 ")}{row.changed}{tr(" · 제거 ")}{row.removed}</li>)}</ul>
        </>}
        <button disabled={formDirty} onClick={() => { if (window.confirm(tr("차이를 확인했으며 최신 저장본 위에 내 초안을 재적용할까요? 기존 저널은 보존합니다."))) void applyDraft(book, true) }}>{tr("최신본 위에 내 초안 재적용")}</button>
      </section>}
      <div className="row-actions hosted-actions">
        <button className="primary" disabled={formDirty || oversized || Boolean(rootError)} onClick={save}>{tr("장부 저장")}</button>
        <button className="outlined" onClick={() => { if (!dirty || window.confirm(tr("저장되지 않은 변경을 버리고 서버에 저장된 장부로 다시 읽을까요?"))) void read() }}>{tr("저장본 다시 읽기")}</button>
        <button className="outlined" disabled={formDirty} onClick={() => setExporting('saved')}>{tr("장부 파일 내려받기")}</button>
        <button className="outlined" disabled={formDirty} onClick={()=>setExporting('draft')}>{tr("미저장 초안 파일 내려받기")}</button>
      </div>
    </fieldset> : <button className="outlined" disabled={busy} onClick={read}>{busy ? tr("불러오는 중…") : tr("다시 읽기")}</button>}
    <WorkspaceRecovery active={active} busy={busy} beforeRestore={() => !dirty || window.confirm(tr("미저장 입력을 버리고 서버 기록으로 복원할까요?"))} restored={read} />
    {exporting && book && <ReauthDialog active={active} close={() => setExporting(undefined)} description={exporting==='saved'?tr("서버에 저장된 장부만 내려받습니다. 미저장 변경을 보존하려면 초안 파일 내려받기를 사용하세요."):tr("미저장 장부 초안을 포함한 평문 JSON입니다. 안전하게 보관하세요.")} submit={async password => {
      const result = await api<{ workspace: Workbook }>('/workspace/export', 'POST', { password, basis:exporting,...(exporting==='draft'?{workspace:book}:{}) })
      downloadJson(`wealthlens-ledger-${exporting}-${today()}.json`, JSON.stringify(result))
      setNotice(tr("파일 내려받기를 요청했습니다. 브라우저 다운로드를 확인하세요."))
    }} />}
  </main>
}

type View = 'sharing' | 'budget' | 'transactions' | 'review' | 'snapshots' | 'simulation' | 'spending' | 'income' | 'ledger' | 'retirement' | 'forecast' | 'tax' | 'account'
const viewTitles: Record<View, string> = localized({ sharing:'공유·보안 기록', budget:'예산·현금흐름', transactions:'거래·원가', review:'대시보드·점검', snapshots:'월간 스냅샷', simulation: '통합 시뮬레이션', spending: '은퇴 지출', income: '은퇴 소득원', ledger: '장부', forecast: '다자산 전망', tax: '세제 검토', retirement: '은퇴 계산기', account: '계정 설정' })

export default function HostedWorkspace() {
  const [session, setSession] = useState<Session | null>()
  const refreshGeneration = useRef(0)
  const [expired, setExpired] = useState(false)
  const [view, setView] = useState<View>('ledger')
  const [visited, setVisited] = useState<Set<View>>(() => new Set(['ledger']))
  const [statuses, setStatuses] = useState<Record<string, { dirty: boolean, busy: boolean }>>({})
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [accountBusy, setAccountBusy] = useState(false)
  const [emailChanged, setEmailChanged] = useState(false)
  const [clock, setClock] = useState(Date.now())
  const report = useCallback((pane: string, status: { dirty: boolean, busy: boolean }) => {
    if (status.busy) setNotice('')
    setStatuses(previous => previous[pane]?.dirty === status.dirty && previous[pane]?.busy === status.busy
      ? previous : { ...previous, [pane]: status })
  }, [])
  const shell = useMemo(() => ({ report, notify: setNotice }), [report])
  const dirty = Object.values(statuses).some(item => item.dirty)
  const busy = accountBusy || Object.values(statuses).some(item => item.busy)

  useEffect(() => {
    const expire = () => setExpired(true)
    window.addEventListener(sessionExpiredEvent, expire)
    const stop = watchSessionChanges()
    return () => { window.removeEventListener(sessionExpiredEvent, expire); stop() }
  }, [])
  useEffect(() => {
    if (!dirty) return
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])
  useEffect(() => {
    if (!session || expired) return
    const timer = setInterval(() => setClock(Date.now()), 30_000)
    return () => clearInterval(timer)
  }, [session, expired])
  useEffect(() => {
    if (session && clock >= Date.parse(session.expires_at)) setExpired(true)
  }, [session, clock])

  async function refresh() {
    setError('')
    const generation = ++refreshGeneration.current
    try { const next = await api<Session>('/auth/session'); if (generation !== refreshGeneration.current) return; sessionStarted(next.owner_id); setSession(next); setClock(Date.now()) }
    catch (reason) {
      if (generation !== refreshGeneration.current) return
      if (reason instanceof ApiError && reason.status === 401) setSession(null)
      else setError(errorMessage(reason))
    }
  }
  useEffect(() => { void refresh() }, [])

  async function authenticated(next: Session) {
    if (session && next.owner_id !== session.owner_id) {
      // Do not log out the account now used by another browser tab.
      throw new ApiError(403, tr("초안을 보존한 원래 계정으로 로그인하세요. 다른 계정에는 복원할 수 없습니다."))
    }
    refreshGeneration.current++; sessionStarted(next.owner_id)
    setSession(next)
    setEmailChanged(false)
    setExpired(false)
    setClock(Date.now())
    setError('')
    if (session) setNotice(tr("다시 로그인했습니다. 원래 화면과 초안을 복원했습니다. 실패했던 작업은 다시 실행하세요."))
  }
  function reset() {
    refreshGeneration.current++; sessionStarted()
    setSession(null); setExpired(false); setView('ledger'); setVisited(new Set(['ledger']))
    setStatuses({}); setNotice(''); setError('')
  }
  async function logout() {
    if (busy || (dirty && !window.confirm(tr("저장되지 않은 변경을 버리고 로그아웃할까요?")))) return
    setNotice('')
    setAccountBusy(true)
    try { await api('/auth/logout', 'POST'); reset() }
    catch (reason) { setError(errorMessage(reason)) }
    finally { setAccountBusy(false) }
  }

  async function deleteAccount(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !window.confirm(dirty ? tr("저장되지 않은 변경과 계정의 모든 데이터를 영구 삭제할까요?") : tr("계정의 모든 데이터를 영구 삭제할까요?"))) return
    const form = moneyFormData(event.currentTarget)
    setNotice('')
    setAccountBusy(true)
    try { await api('/account', 'DELETE', Object.fromEntries(form)); reset() }
    catch (reason) { setError(errorMessage(reason)) }
    finally { setAccountBusy(false) }
  }

  if (session === undefined) return <main className="shell hosted-shell">
    {error ? <><p className="error" role="alert">{systemText(error)}</p><button onClick={refresh}>{tr("다시 시도")}</button></> : <p role="status">{tr("계정을 확인하고 있습니다…")}</p>}
  </main>
  if (!session) return <Login done={authenticated} notice={emailChanged ? tr("이메일을 변경했습니다. 새 이메일과 기존 암호로 다시 로그인하세요.") : undefined} />
  const active = (pane: View) => !expired && pane === view
  return <HostedState.Provider value={shell}>
    {expired && <Login done={authenticated} resume={session.email} />}
    <div hidden={expired}>
      <nav className="hosted-nav" aria-label={tr("장부 메뉴")}>
        <span>{session.email}</span>
        {(Object.keys(viewTitles) as View[]).map(pane => <button key={pane} disabled={busy}
          aria-pressed={view === pane} onClick={() => { if (!busy) { setVisited(previous => new Set([...previous, pane])); setView(pane) } }}>
          {viewTitles[pane]}{statuses[pane]?.dirty && tr(" · 미저장")}
        </button>)}
        <a href="/demo" target="_blank" rel="noreferrer noopener">{tr("합성 데모 체험")}</a>
        <button disabled={busy} onClick={logout}>{tr("장부 계정 로그아웃")}</button>
      </nav>
      {busy && <p className="shell" role="status">{tr("요청 처리 중입니다. 완료 후 화면을 이동할 수 있습니다.")}</p>}
      {dirty && <p className="shell" role="status">{tr("저장되지 않은 변경이 있습니다. 이 창을 닫거나 새로고침하기 전에 저장하세요.")}</p>}
      <p className="shell">{tr("세션 만료 · ")}{new Date(session.expires_at).toLocaleString(localeTag())}</p>
      {Date.parse(session.expires_at) - clock <= 10 * 60_000 && <p className="shell" role="status">{tr("10분 이내에 세션이 만료됩니다. 변경 사항을 저장하세요.")}</p>}
      {error && <p className="shell error" role="alert">{systemText(error)}</p>}
      {notice && <p className="shell" role="status">{systemText(notice)}</p>}
      {view !== 'retirement' && <InputGuide topic={view} shell />}
      <div hidden={!active('ledger')}><Ledger active={active('ledger')} /></div>
      {visited.has('sharing') && <div hidden={!active('sharing')}><HostedSharing active={active('sharing')} /></div>}
      {visited.has('budget') && <div hidden={!active('budget')}><HostedBudget active={active('budget')} /></div>}
      {visited.has('transactions') && <div hidden={!active('transactions')}><HostedTransactions active={active('transactions')} /></div>}
      {visited.has('forecast') && <div hidden={!active('forecast')}><HostedForecast active={active('forecast')} /></div>}
      {visited.has('review') && <div hidden={!active('review')}><HostedReview active={active('review')} /></div>}
      {visited.has('snapshots') && <div hidden={!active('snapshots')}><HostedSnapshots active={active('snapshots')} /></div>}
      {visited.has('simulation') && <div hidden={!active('simulation')}><HostedSimulation active={active('simulation')} /></div>}
      {visited.has('spending') && <div hidden={!active('spending')}><HostedSpending active={active('spending')} /></div>}
      {visited.has('income') && <div hidden={!active('income')}><HostedIncome active={active('income')} /></div>}
      {visited.has('tax') && <div hidden={!active('tax')}><HostedTax active={active('tax')} /></div>}
      {visited.has('retirement') && <div hidden={!active('retirement')}><App hosted active={active('retirement')} /></div>}
      {visited.has('account') && <div hidden={!active('account')}><main className="shell hosted-shell"><HostedSessions active={active('account')} />{active('account') && session.can_issue_invites === true && <HostedAdminInvites key={'invite:' + session.owner_id} totpRequired={session.admin_totp_required === true} />}{active('account') && <HostedEmailChange key={'email:' + session.owner_id} dirty={dirty} done={() => { reset(); setEmailChanged(true) }} />}<section className="panel hosted-panel">
        <h1>{tr("계정 삭제")}</h1>
        <p>{tr("이 계정의 장부·이력·스냅샷·점검 설정·전망·은퇴 보관함을 영구 삭제합니다. 필요한 파일은 삭제 전에 내려받으세요.")}</p>
        <form className="hosted-form" onSubmit={deleteAccount}>
          <label>{tr("삭제 확인용 계정 암호")}<input name="password" type="password" required autoComplete="current-password" /></label>
          <label>{tr("확인 문구 DELETE")}<input name="confirmation" required pattern="DELETE" /></label>
          <button disabled={busy} className="primary delete">{tr("계정과 데이터 영구 삭제")}</button>
        </form>
      </section></main></div>}
    </div>
  </HostedState.Provider>
}
