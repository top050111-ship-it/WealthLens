import { useCallback, useEffect, useMemo, useState } from 'react'
import App from './App'
import { downloadJson } from './download'
import HostedForecast from './HostedForecast'
import HostedTax from './HostedTax'
import { api, ApiError, errorMessage } from './hostedApi'
import { parseLedgerCsv } from './ledgerCsv'
import { HostedState, sessionExpiredEvent, useHostedStatus } from './hostedState'
import { csvBytesLimit, jsonBytes, ledgerBytesLimit, sizeMessage } from './ledgerBackup'

type Values = Record<string, string | number | null | Quote>
type Quote = { krw_per_usd: string, as_of: string, source: string }
const panes = ['accounts', 'assets', 'buckets', 'liabilities', 'deposits', 'journal'] as const
type Pane = typeof panes[number]
type Workbook = Record<Pane, Values[]> & {
  version: 1, as_of: string, spending_krw: number | null, concentration_bps: number | null,
}
type Summary = {
  known_assets_krw: number, total_debt_krw: number, net_worth_krw: number | null, cash_months: number | null
  missing_valuations: string[]
  valued_by_type_krw: Record<string, number>
  buckets: { id: string, name: string, valued_krw: number, progress: number | null, due: string, past_due: boolean }[]
  deposit_maturities: { id: string, maturity: string, gross_krw: number, net_krw: number | null }[]
  concentrated: { id: string, name: string, ratio: number }[]
  concentration_applicable: boolean
}
type Saved = { revision: string | null, workspace: Workbook | null, summary: Summary | null }
type Field = {
  name: string, label: string, type?: 'number' | 'date' | 'url' | 'textarea', optional?: boolean, options?: Options,
}
type Options = [string, string][]
const titles: Record<Pane, string> = {
  accounts: '계좌', assets: '자산', buckets: '버킷', liabilities: '부채', deposits: '예적금 계약', journal: '가설 저널',
}
const accountTypes: Options = [
  ['general', '일반'], ['isa', 'ISA'], ['pension', '연금저축'], ['irp', 'IRP'], ['dc', 'DC'],
  ['youth_savings', '청년도약'], ['housing', '청약'], ['tax_free', '비과세종합저축'],
]
const assetTypes: Options = [
  ['cash', '현금성'], ['deposit', '예금성'], ['bond', '채권'], ['equity', '주식'], ['fund', '펀드·ETF'],
  ['pension', '연금'], ['alternative', '대안 자산'], ['property', '부동산'], ['insurance', '보험'],
]
const conclusions: Options = [['open', '열림'], ['supported', '확인'], ['refuted', '반박'], ['insufficient', '근거 부족']]
const won = (value: number) => value.toLocaleString('ko-KR') + '원'
const today = () => new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul' }).format(new Date())
const blankWorkbook = (): Workbook => ({
  version: 1, as_of: today(), spending_krw: null, concentration_bps: null,
  accounts: [], assets: [], buckets: [], liabilities: [], deposits: [], journal: [],
})

type Session = { email: string, owner_id: string, expires_at: string }

function Login({ done, resume }: { done: (session: Session) => void, resume?: string }) {
  const [mode, setMode] = useState<'login' | 'activate' | 'reset'>('login')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setError('')
    setBusy(true)
    try {
      await api<{ email: string }>('/auth/' + mode, 'POST', Object.fromEntries(form))
      await done(await api<Session>('/auth/session'))
    } catch (reason) { setError(errorMessage(reason)) }
    finally { setBusy(false) }
  }
  const modeLabels = { login: '로그인', activate: '초대 코드 사용', reset: '복구 코드 사용' }
  return <main className="shell hosted-shell">
    <section className="panel hosted-login">
      <h1>{resume ? '세션 만료 · 다시 로그인' : 'WealthLens 계정'}</h1>
      {resume && <p role="alert">로그인 세션이 만료됐습니다. 미저장 초안과 원래 화면을 이 창에 보관했습니다. {resume} 계정으로 다시 로그인하세요. 새로고침하면 초안이 사라집니다.</p>}
      {!resume && <div className="segmented">
        {(['login', 'activate', 'reset'] as const).map(item => <button key={item} disabled={busy}
          aria-pressed={item === mode} onClick={() => { setMode(item); setError('') }}>{modeLabels[item]}</button>)}
      </div>}
      <form className="hosted-form" onSubmit={submit} key={mode}>
        {mode === 'login' ? <label>이메일<input name="email" type="email" required autoComplete="username" defaultValue={resume} readOnly={Boolean(resume)} /></label>
          : <label>일회용 코드<input name="code" required autoComplete="one-time-code" minLength={43} maxLength={43} /></label>}
        <label>계정 암호<input type="password" name="password" required maxLength={128}
          minLength={mode === 'login' ? 1 : 12} autoComplete={mode === 'login' ? 'current-password' : 'new-password'} /></label>
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>{modeLabels[mode]}</button>
      </form>
    </section>
  </main>
}

const name: Field = { name: 'name', label: '이름' }
const dateField = (key: string, label: string, optional = false): Field => ({ name: key, label, type: 'date', optional })
const amount = (key: string, label: string, optional = false): Field => ({ name: key, label, type: 'number', optional })
const optionsFrom = (rows: Values[], identifier = 'id'): Options =>
  rows.map(row => [String(row[identifier]), String(row.name ?? row.title)])

function fields(pane: Pane, book: Workbook): Field[] {
  switch (pane) {
    case 'accounts': return [name, { name: 'institution', label: '금융기관' },
      { name: 'type', label: '계좌 유형', options: accountTypes }, dateField('opened', '개설일'), dateField('maturity', '만기일', true)]
    case 'assets': return [name, { name: 'account_id', label: '계좌', options: optionsFrom(book.accounts) },
      { name: 'bucket_id', label: '버킷', options: optionsFrom(book.buckets), optional: true },
      { name: 'type', label: '자산 유형', options: assetTypes },
      { name: 'currency', label: '평가 통화', options: [['KRW', 'KRW'], ['USD', 'USD']] },
      amount('minor_value', '평가액 (KRW는 원, USD는 센트)'), dateField('valuation_date', '평가일'),
      { name: 'fx', label: 'USD 환율 (1달러당 원화, 선택)', optional: true }, dateField('fx_date', '환율 기준일', true),
      { name: 'fx_source', label: '환율 출처 URL', optional: true, type: 'url' }]
    case 'buckets': return [name, amount('target_krw', '목표액 (원)'), dateField('due', '목표일')]
    case 'liabilities': return [name, amount('balance_krw', '대출 잔액 (원)'),
      amount('annual_rate_bps', '약정 연 금리 (bp, 100bp = 1%)'),
      amount('monthly_payment_krw', '월 상환액 (원)'), dateField('maturity', '만기일', true)]
    case 'deposits': return [
      { name: 'asset_id', label: '기록한 예금성 자산', options: optionsFrom(book.assets.filter(row => row.type === 'deposit' && row.currency === 'KRW')) },
      dateField('opens', '가입일'), dateField('matures', '만기일'), amount('annual_rate_bps', '약정 연 금리 (bp, 100bp = 1%)'),
      amount('monthly_contribution_krw', '추가 월 납입액 (정기예금은 0원)'), amount('interest_tax_bps', '직접 확인한 이자 과세율 (bp)', true),
    ]
    case 'journal': return [{ name: 'title', label: '제목' }, { name: 'hypothesis', label: '가설', type: 'textarea' },
      { name: 'revisit_condition', label: '재검토 조건', type: 'textarea' }, dateField('as_of', '관측일'),
      { name: 'evidence', label: '근거 URL', type: 'url', optional: true },
      { name: 'conclusion', label: '판단', options: conclusions }]
  }
}

function SummaryView({ summary }: { summary: Summary }) {
  return <section className="panel hosted-panel">
    <h2>저장한 장부 요약</h2>
    <div className="hosted-metrics">
      <div>확인된 자산<strong>{won(summary.known_assets_krw)}</strong></div>
      <div>부채<strong>{won(summary.total_debt_krw)}</strong></div>
      <div>순자산<strong>{summary.net_worth_krw === null ? '환율 확인 필요' : won(summary.net_worth_krw)}</strong></div>
      <div>현금으로 충당 가능한 기간<strong>{summary.cash_months === null ? '입력 필요' : summary.cash_months.toFixed(1) + '개월'}</strong></div>
    </div>
    {summary.missing_valuations.length > 0 && <p>달러 자산 {summary.missing_valuations.length}개의 환율이 필요합니다.</p>}
    {Object.entries(summary.valued_by_type_krw).map(([key, value]) => <p key={key}>
      {assetTypes.find(([type]) => key === type)?.[1] ?? key} · {won(value)}
    </p>)}
    {summary.buckets.length > 0 && <><h3>목표 달성률</h3>{summary.buckets.map(bucket => <p key={bucket.id}>
      {bucket.name} · {bucket.progress === null ? '평가·목표액 확인 필요' : (100 * bucket.progress).toFixed(1) + '%'}
      {' · '}{bucket.due}{bucket.past_due && ' · 목표일 경과'}
    </p>)}</>}
    {summary.concentration_applicable && <p>{summary.concentrated.length
      ? summary.concentrated.map(row => `${row.name} ${(row.ratio * 100).toFixed(1)}%`).join(' · ') + ' 집중도 기준 초과'
      : '설정한 집중도 기준을 초과한 종목이 없습니다.'}</p>}
    {summary.deposit_maturities.length > 0 && <><h3>예적금 예상 만기</h3>{summary.deposit_maturities.map(deposit => <p key={deposit.id}>
      {deposit.maturity} · 세전 {won(deposit.gross_krw)} · {deposit.net_krw === null ? '과세율 입력 필요' : '세후 ' + won(deposit.net_krw)}
    </p>)}</>}
  </section>
}

function BookEditor({ book, change, formChanged, formDirty }: { book: Workbook, change: (book: Workbook) => void, formChanged: (dirty: boolean) => void, formDirty: boolean }) {
  const [pane, setPane] = useState<Pane>('accounts')
  const [editing, setEditing] = useState<number | 'new'>('new')
  const fieldList = fields(pane, book)
  const row = typeof editing === 'number' ? book[pane][editing] : undefined
  const quote = typeof row?.quote === 'object' ? row.quote : null
  const quoteFields: Record<string, string | undefined> = { fx: quote?.krw_per_usd, fx_date: quote?.as_of, fx_source: quote?.source }
  const selectedAsset = pane === 'deposits' ? 'asset_id' : 'id'
  const available = fieldList.every(field => field.optional || !field.options || field.options.length > 0)
  function discardForm() {
    if (formDirty && !window.confirm('편집 중인 항목의 입력을 버릴까요?')) return false
    formChanged(false)
    return true
  }
  function commit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const item: Values = { ...row }
    for (const field of fieldList) {
      const value = String(form.get(field.name) ?? '')
      if (!['fx', 'fx_date', 'fx_source'].includes(field.name)) {
        item[field.name] = value === '' ? null : field.type === 'number' ? Number(value) : value.trim()
      }
    }
    if (pane !== 'deposits') item.id ??= crypto.randomUUID()
    if (pane === 'assets') {
      const rate = String(form.get('fx')).trim()
      item.quote = rate ? { krw_per_usd: rate, as_of: String(form.get('fx_date')), source: String(form.get('fx_source')) } : null
    }
    if (pane === 'journal') item.version = Number(row?.version ?? 0) + 1
    const next = [...book[pane]]
    if (typeof editing === 'number' && pane !== 'journal') next[editing] = item
    else next.push(item)
    change({ ...book, [pane]: next })
    setEditing('new')
    formChanged(false)
    event.currentTarget.reset()
  }
  return <section className="panel hosted-panel">
    <h2>장부 항목</h2>
    <label className="hosted-select">항목 종류<select aria-label="항목 종류" value={pane} onChange={event => { if (discardForm()) { setPane(event.target.value as Pane); setEditing('new') } }}>
      {panes.map(key => <option key={key} value={key}>{titles[key]}</option>)}
    </select></label>
    <ul className="hosted-records">{book[pane].map((item, index) => {
      const latest = !book[pane].slice(index + 1).some(other => other.id === item.id)
      return <li key={String(item[selectedAsset]) + ':' + String(item.version ?? index)}>
        <strong>{String(item.name ?? item.title ?? book.assets.find(asset => asset.id === item.asset_id)?.name ?? '')}
          {pane === 'journal' && ` · v${item.version}`}</strong>
        <div className="row-actions">
          {(pane !== 'journal' || latest) && <button onClick={() => { if (discardForm()) setEditing(index) }}>{pane === 'journal' ? '후속 기록' : '수정'}</button>}
          {pane !== 'journal' && <button onClick={() => {
            if (!discardForm()) return
            change({ ...book, [pane]: book[pane].filter((_, position) => position !== index) })
            setEditing('new')
          }}>제거</button>}
        </div>
      </li>
    })}</ul>
    {available ? <form className="hosted-form" key={pane + editing} onSubmit={commit} onChange={() => formChanged(true)}>
      {fieldList.map(field => {
        const value = quoteFields[field.name] ?? row?.[field.name]
        const fallback = field.type === 'date' && !field.optional ? book.as_of : field.name === 'monthly_contribution_krw' ? 0 : ''
        const initial = (value ?? fallback).toString()
        return <label key={field.name}>{field.label}{field.options ? <select name={field.name} aria-label={field.label} defaultValue={initial}
          required={!field.optional}>
          <option value="">{field.optional ? '해당 없음' : '선택'}</option>
          {field.options.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select> : field.type === 'textarea' ? <textarea name={field.name} defaultValue={initial} required maxLength={2000} />
          : <input name={field.name} type={field.type ?? 'text'} defaultValue={initial} required={!field.optional}
            min={field.type === 'number' ? 0 : undefined} maxLength={field.type === 'url' ? 2048 : 120} />}</label>
      })}
      <button className="outlined">{row ? '초안에 수정 반영' : '초안에 추가'}</button>
      <button type="reset" onClick={event => { if (discardForm()) setEditing('new'); else event.preventDefault() }}>편집 취소</button>
    </form> : <p>먼저 연결할 계좌 또는 예금성 자산을 입력하세요.</p>}
  </section>
}

function Ledger({ active }: { active: boolean }) {
  const [saved, setSaved] = useState<Saved>()
  const [book, setBook] = useState<Workbook>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [importAccount, setImportAccount] = useState('')
  const [imported, setImported] = useState<Values[]>()
  const [restored, setRestored] = useState<Workbook>()
  const [undoBook, setUndoBook] = useState<Workbook>()
  const [journalConflict, setJournalConflict] = useState(false)
  const [baseline, setBaseline] = useState('')
  const [formDirty, setFormDirty] = useState(false)
  const [editorKey, setEditorKey] = useState(0)
  const dirty = Boolean(book && JSON.stringify(book) !== baseline) || formDirty
  const notify = useHostedStatus('ledger', dirty, busy)
  const requestBytes = book && saved ? jsonBytes({ revision: saved.revision, workspace: book }) : 0
  const oversized = requestBytes > ledgerBytesLimit


  function failure(reason: unknown) {
    setError(errorMessage(reason))
  }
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
      setRestored(undefined)
      setImported(undefined)
      setNotice('')
    } catch (reason) { failure(reason) }
    finally { setBusy(false) }
  }
  useEffect(() => { if (active && !book) void read() }, [active])

  async function save() {
    if (!book || !saved || formDirty || oversized) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const next = await api<Saved>('/workspace', 'PUT', { revision: saved.revision, workspace: book })
      setSaved(next)
      setBook(next.workspace!)
      setBaseline(JSON.stringify(next.workspace))
      notify?.('장부를 저장했습니다.')
    } catch (reason) { failure(reason) }
    finally { setBusy(false) }
  }

  async function selectFile(file: File | undefined, format: 'csv' | 'json') {
    if (!file || !book) return
    setError('')
    setRestored(undefined)
    setImported(undefined)
    setBusy(true)
    try {
      const limit = format === 'json' ? ledgerBytesLimit : csvBytesLimit
      if (file.size > limit) throw new Error('파일이 너무 큽니다. ' + sizeMessage(file.size, limit))
      const text = await file.text()
      if (format === 'csv') {
        if (!book.accounts.some(row => row.id === importAccount)) throw new Error('먼저 가져올 계좌를 선택하세요.')
        setImported(await parseLedgerCsv(text, importAccount, book.as_of))
      } else {
        const backup = JSON.parse(text)
        const payload = { revision: saved?.revision ?? null, workspace: backup }
        if (jsonBytes(payload) > ledgerBytesLimit) throw new Error('검증 요청이 너무 큽니다. ' + sizeMessage(jsonBytes(payload), ledgerBytesLimit))
        const validation = await api<{ workspace: Workbook, journal_conflict: boolean, revision: string | null }>('/workspace/validate', 'POST', payload)
        setRestored(validation.workspace)
        setJournalConflict(validation.journal_conflict)
        if (validation.revision !== saved?.revision) setError('다른 창에서 저장본이 변경됐습니다. 저장 시 리비전 충돌이 발생할 수 있습니다.')
      }
    } catch (reason) {
      setError(reason instanceof SyntaxError ? '장부 JSON 파일을 읽을 수 없습니다.' :
        reason instanceof Error ? reason.message : '가져올 파일을 확인하세요.')
    } finally { setBusy(false) }
  }

  return <main className="shell hosted-shell">
    <h1>내 장부</h1>
    {dirty && <p role="status">장부 · 저장되지 않은 변경이 있습니다.{formDirty && ' 편집 중인 항목을 초안에 반영하거나 편집을 취소하세요.'}</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {saved?.summary && <SummaryView summary={saved.summary} />}
    {book ? <fieldset className="hosted-book" disabled={busy}>
      <div className="panel hosted-panel hosted-settings">
        <label>기준일<input type="date" value={book.as_of} onChange={event => setBook({ ...book, as_of: event.target.value })} /></label>
        <label>월 생활비 (원)<input type="number" min={0} value={book.spending_krw ?? ''}
          onChange={event => setBook({ ...book, spending_krw: event.target.value ? event.target.valueAsNumber : null })} /></label>
        <label>집중 비중 기준 (bp)<input type="number" min={0} max={10000} value={book.concentration_bps ?? ''}
          onChange={event => setBook({ ...book, concentration_bps: event.target.value ? event.target.valueAsNumber : null })} /></label>
      </div>
      <BookEditor key={editorKey} book={book} change={setBook} formChanged={setFormDirty} formDirty={formDirty} />
      <section className="panel hosted-panel">
        <h2>장부 파일 가져오기</h2>
        <p>JSON 백업은 계정 서버에서 형식과 연결을 검증합니다. 검증은 저장하지 않으며, 초안에 적용한 뒤 장부 저장을 눌러야 계정에 반영됩니다.</p>
        <div className="hosted-form">
          <label>가져올 CSV의 계좌<select aria-label="가져올 CSV의 계좌" value={importAccount}
            onChange={event => { setImportAccount(event.target.value); setImported(undefined) }}>
            <option value="">계좌 선택</option>
            {optionsFrom(book.accounts).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select></label>
          <label>자산 CSV<input type="file" accept=".csv,text/csv" disabled={!importAccount} onChange={event => {
            const file = event.target.files?.[0]
            event.currentTarget.value = ''
            void selectFile(file, 'csv')
          }} /></label>
          <label>장부 JSON 백업<input type="file" accept=".json,application/json" onChange={event => {
            const file = event.target.files?.[0]
            event.currentTarget.value = ''
            void selectFile(file, 'json')
          }} /></label>
        </div>
        {imported && <div className="row-actions">
          <p>자산 {imported.length}행 · 달러 행은 환율을 별도로 확인하세요.</p>
          <button className="outlined" disabled={formDirty} onClick={() => {
            const values = new Map(book.assets.map(asset => [asset.id, asset]))
            for (const asset of imported) {
              const old = values.get(asset.id)
              values.set(asset.id, old ? { ...asset, bucket_id: old.bucket_id } : asset)
            }
            setBook({ ...book, assets: [...values.values()] }); setImported(undefined)
          }}>CSV를 초안에 적용</button>
          <button onClick={() => setImported(undefined)}>취소</button>
        </div>}
        {restored && <div className="row-actions">
          <p>기준일 {restored.as_of} · {panes.map(pane => `${titles[pane]} ${restored[pane].length}개`).join(' · ')} · 저널 {restored.journal.length ? '포함' : '없음'} · 현재 장부 초안을 교체합니다.</p>
          {journalConflict && <p role="alert" className="error">서버의 기존 저널 이력과 다릅니다. 구버전·분기 백업은 적용해도 현재 저장 경로에서 409로 거부됩니다. 저장 이력을 보존한 백업을 사용하세요.</p>}
          <button className="outlined" disabled={formDirty} onClick={() => {
            if (!window.confirm('현재 초안을 백업으로 교체할까요? 교체 전 초안은 되돌릴 수 있습니다.')) return
            setUndoBook(book); setBook(restored); setRestored(undefined); setImportAccount(''); setEditorKey(key => key + 1)
          }}>백업을 초안에 적용</button>
          <button onClick={() => setRestored(undefined)}>취소</button>
        </div>}
      </section>
      {undoBook && <button className="outlined" disabled={formDirty} onClick={() => {
        if (!window.confirm('백업 적용 전 초안으로 되돌릴까요?')) return
        setBook(undoBook); setUndoBook(undefined); setEditorKey(key => key + 1); setNotice('백업 적용 전 초안을 복원했습니다.')
      }}>백업 적용 되돌리기</button>}
      <p role={oversized ? 'alert' : undefined} className={oversized ? 'error' : undefined}>장부 저장 크기 · {sizeMessage(requestBytes, ledgerBytesLimit)}{oversized && ' · 허용 크기를 초과하여 저장할 수 없습니다.'}</p>
      <div className="row-actions hosted-actions">
        <button className="primary" disabled={formDirty || oversized} onClick={save}>장부 저장</button>
        <button className="outlined" onClick={() => { if (!dirty || window.confirm('저장되지 않은 변경을 버리고 서버에 저장된 장부로 다시 읽을까요?')) void read() }}>저장본 다시 읽기</button>
        <button className="outlined" onClick={() => {
          if (window.confirm('평가액이 포함된 장부를 일반 JSON 파일로 내려받을까요?')) downloadJson('wealthlens-ledger.json', JSON.stringify(book))
        }}>장부 파일 내려받기</button>
      </div>
    </fieldset> : <button className="outlined" disabled={busy} onClick={read}>{busy ? '불러오는 중…' : '다시 읽기'}</button>}
  </main>
}

type View = 'ledger' | 'retirement' | 'forecast' | 'tax' | 'account'
const viewTitles: Record<View, string> = { ledger: '장부', forecast: '다자산 전망', tax: '세제 검토', retirement: '은퇴 계산기', account: '계정 설정' }

export default function HostedWorkspace() {
  const [session, setSession] = useState<Session | null>()
  const [expired, setExpired] = useState(false)
  const [view, setView] = useState<View>('ledger')
  const [visited, setVisited] = useState<Set<View>>(() => new Set(['ledger']))
  const [statuses, setStatuses] = useState<Record<string, { dirty: boolean, busy: boolean }>>({})
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [accountBusy, setAccountBusy] = useState(false)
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
    return () => window.removeEventListener(sessionExpiredEvent, expire)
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
    try { setSession(await api<Session>('/auth/session')); setClock(Date.now()) }
    catch (reason) {
      if (reason instanceof ApiError && reason.status === 401) setSession(null)
      else setError(errorMessage(reason))
    }
  }
  useEffect(() => { void refresh() }, [])

  async function authenticated(next: Session) {
    if (session && next.owner_id !== session.owner_id) {
      await api('/auth/logout', 'POST')
      throw new ApiError(403, '초안을 보존한 원래 계정으로 로그인하세요. 다른 계정에는 복원할 수 없습니다.')
    }
    setSession(next)
    setExpired(false)
    setClock(Date.now())
    setError('')
    if (session) setNotice('다시 로그인했습니다. 원래 화면과 초안을 복원했습니다. 실패했던 작업은 다시 실행하세요.')
  }
  function reset() {
    setSession(null); setExpired(false); setView('ledger'); setVisited(new Set(['ledger']))
    setStatuses({}); setNotice(''); setError('')
  }
  async function logout() {
    if (busy || (dirty && !window.confirm('저장되지 않은 변경을 버리고 로그아웃할까요?'))) return
    setNotice('')
    setAccountBusy(true)
    try { await api('/auth/logout', 'POST'); reset() }
    catch (reason) { setError(errorMessage(reason)) }
    finally { setAccountBusy(false) }
  }

  async function deleteAccount(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !window.confirm(dirty ? '저장되지 않은 변경과 계정의 모든 데이터를 영구 삭제할까요?' : '계정의 모든 데이터를 영구 삭제할까요?')) return
    const form = new FormData(event.currentTarget)
    setNotice('')
    setAccountBusy(true)
    try { await api('/account', 'DELETE', Object.fromEntries(form)); reset() }
    catch (reason) { setError(errorMessage(reason)) }
    finally { setAccountBusy(false) }
  }

  if (session === undefined) return <main className="shell hosted-shell">
    {error ? <><p className="error" role="alert">{error}</p><button onClick={refresh}>다시 시도</button></> : <p role="status">계정을 확인하고 있습니다…</p>}
  </main>
  if (!session) return <Login done={authenticated} />
  const active = (pane: View) => !expired && pane === view
  return <HostedState.Provider value={shell}>
    {expired && <Login done={authenticated} resume={session.email} />}
    <div hidden={expired}>
      <nav className="hosted-nav" aria-label="장부 메뉴">
        <span>{session.email}</span>
        {(Object.keys(viewTitles) as View[]).map(pane => <button key={pane} disabled={busy}
          aria-pressed={view === pane} onClick={() => { if (!busy) { setVisited(previous => new Set([...previous, pane])); setView(pane) } }}>
          {viewTitles[pane]}{statuses[pane]?.dirty && ' · 미저장'}
        </button>)}
        <button disabled={busy} onClick={logout}>장부 계정 로그아웃</button>
      </nav>
      {busy && <p className="shell" role="status">요청 처리 중입니다. 완료 후 화면을 이동할 수 있습니다.</p>}
      {dirty && <p className="shell" role="status">저장되지 않은 변경이 있습니다. 이 창을 닫거나 새로고침하기 전에 저장하세요.</p>}
      <p className="shell">세션 만료 · {new Date(session.expires_at).toLocaleString('ko-KR')}</p>
      {Date.parse(session.expires_at) - clock <= 10 * 60_000 && <p className="shell" role="status">10분 이내에 세션이 만료됩니다. 변경 사항을 저장하세요.</p>}
      {error && <p className="shell error" role="alert">{error}</p>}
      {notice && <p className="shell" role="status">{notice}</p>}
      <div hidden={!active('ledger')}><Ledger active={active('ledger')} /></div>
      {visited.has('forecast') && <div hidden={!active('forecast')}><HostedForecast active={active('forecast')} /></div>}
      {visited.has('tax') && <div hidden={!active('tax')}><HostedTax /></div>}
      {visited.has('retirement') && <div hidden={!active('retirement')}><App hosted active={active('retirement')} /></div>}
      {visited.has('account') && <div hidden={!active('account')}><main className="shell hosted-shell"><section className="panel hosted-panel">
        <h1>계정 삭제</h1>
        <p>이 계정의 장부·전망·은퇴 보관함을 영구 삭제합니다. 필요한 파일은 삭제 전에 내려받으세요.</p>
        <form className="hosted-form" onSubmit={deleteAccount}>
          <label>계정 암호<input name="password" type="password" required autoComplete="current-password" /></label>
          <label>확인 문구 DELETE<input name="confirmation" required pattern="DELETE" /></label>
          <button disabled={busy} className="primary delete">계정과 데이터 영구 삭제</button>
        </form>
      </section></main></div>}
    </div>
  </HostedState.Provider>
}
