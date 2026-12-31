import MoneyInput from './MoneyInput'
import {currency,language} from './i18n'
import {systemText} from './systemText'
import { localized, localeTag, t as tr } from './i18n'
import { useEffect, useRef, useState } from 'react'
import { api, errorMessage } from './hostedApi'
import { useHostedStatus } from './hostedState'

type Source = { label: string, url: string }
type Estimate = {
  status: 'needs_rule' | 'estimated', synthetic?: boolean, year?: number, reason?: string,
  rule?: { id: string, version: string, official_source?: string, legal_basis?: string, verified_at?: string, effective_from?: string, effective_to?: string, sources?: Source[] },
  remaining_contribution_krw?: number | null, earliest_exit?: string, term_met?: boolean, estimated_tax_krw?: number | null,
  contribution_total_known?: boolean, non_credit_pension_paid_krw?: number | null,
  ignored_income_fields?: string[],
  eligible_credit_base_krw?: number, estimated_credit_krw?: number | null, income_required?: boolean,
  excess?: Record<string, number>, limit_exceeded?: boolean,
}
type Catalog = { status: string, synthetic?: boolean, verified_review?: boolean, preview_only?: boolean, years: number[], rejected_count: number, rules: { kind: string, year: number, version: string, effective_from?: string, effective_to?: string }[], future_verified_years: number[], expiry_warnings?: { kind: string, effective_to: string, days_remaining: number, successor_from?: string | null }[], warnings?: { activation_date: string, reason: string }[] }
type Account = { id: string, name: string, type: string, opened: string, isa_variant: string | null }
const inputs = localized({
  isa: [['paid_current_krw', '올해 납입액'], ['lifetime_paid_krw', '전체 납입액'], ['eligible_carry_krw', '확인한 이월 한도'], ['eligible_net_gain_krw', '과세 대상 손익 통산액']],
  pension: [['employment_income_krw', '총급여'], ['comprehensive_income_krw', '종합소득금액'], ['pension_paid_krw', '올해 연금저축의 공제 신청 대상 납입액'], ['other_eligible_pension_paid_krw', '올해 IRP·DC의 공제 대상 추가 납입액'], ['non_credit_pension_paid_krw', '올해 공제 제외 추가 납입액 (위 두 금액에 포함하지 않은 금액, 선택)']],
})
const syntheticDrafts = {
  isa: { as_of: '2024-06-01', opened: '2021-06-01', variant: 'standard', paid_current_krw: '500', lifetime_paid_krw: '1500', eligible_carry_krw: '300', eligible_net_gain_krw: '400' },
  pension: { as_of: '2024-12-31', income_basis: 'employment', employment_income_krw: '5000', pension_paid_krw: '800', other_eligible_pension_paid_krw: '400', non_credit_pension_paid_krw: '0' },
}
const verifiedPreviewDrafts = {
  isa: { as_of: '2026-12-22', opened: '2022-12-22', variant: 'standard', paid_current_krw: '10000000', lifetime_paid_krw: '30000000', eligible_carry_krw: '20000000', eligible_net_gain_krw: '5000000' },
  pension: { as_of: '2026-12-22', income_basis: 'employment', employment_income_krw: '55000000', pension_paid_krw: '6000000', other_eligible_pension_paid_krw: '3000000', non_credit_pension_paid_krw: '0' },
}
const syntheticWarning = '합성 세제 규칙 · 임의의 테스트 숫자이며 실제 법령·세율이 아닙니다. 실제 재무정보는 입력하지 마세요.'
const won = (amount: number) => (language()==='en'?currency(amount):amount.toLocaleString(localeTag()) + tr("원"))
const reasons: Record<string, string> = localized({ missing_catalog: '관리자가 세제 규칙 카탈로그를 아직 설정하지 않았습니다.', no_valid_rules: '사용할 수 있는 유효 규칙이 없습니다.', year_unavailable: '입력한 날짜에 사용할 규칙이 없습니다. 유효기간 밖 날짜는 계산하지 않습니다.', future_verification: '확인일이 미래인 규칙은 아직 사용할 수 없습니다.', income_threshold_missing: '종합소득 판정 기준이 규칙에 없어 관리자 확인이 필요합니다.', ordinary_scope_unconfirmed: '일반 규칙 적용 범위를 확인하지 않았습니다. 특례 또는 확인되지 않은 입력은 계산하지 않습니다.', isa_leap_term_unavailable: '윤년 개설일의 의무기간은 금융기관의 확인이 필요합니다.' })
const excessNames: Record<string, string> = localized({ annual_contribution_krw: '연간 납입', lifetime_contribution_krw: '전체 납입', contribution_krw: '납입 한도', pension_credit_krw: '연금저축 공제', combined_credit_krw: '합산 공제' })

export default function HostedTax({ active = true }: { active?: boolean }) {
  const [kind, setKind] = useState<'isa' | 'pension'>('isa')
  const [drafts, setDrafts] = useState<Record<string, Record<string, string>>>({ isa: {}, pension: { income_basis: 'employment' } })
  const [result, setResult] = useState<Estimate>()
  const [error, setError] = useState('')
  const [catalogError, setCatalogError] = useState('')
  const [catalog, setCatalog] = useState<Catalog>()
  const [accounts, setAccounts] = useState<Account[]>([])
  const [account, setAccount] = useState('')
  const [scope, setScope] = useState({ isa: false, pension: false })
  const [busy, setBusy] = useState(false)
  const [dirty, setDirty] = useState(false)
  const foreground = useRef(active)
  foreground.current = active
  const generation = useRef(0)
  useHostedStatus('tax', dirty, busy)
  const draft = drafts[kind]
  const set = (field: string, value: string) => {
    setDrafts(previous => ({ ...previous, [kind]: { ...previous[kind], [field]: value } }))
    setScope(previous => ({ ...previous, [kind]: false })); setDirty(true); setResult(undefined)
  }
  async function load() {
    if (!foreground.current) return
    const request = ++generation.current
    setCatalogError('')
    try {
      const rules = await api<Catalog>('/tax/rules')
      if (request !== generation.current || !foreground.current) return
      setCatalog(rules)
      if (rules.synthetic || rules.preview_only) { setAccounts([]); setAccount(''); return }
      const saved = await api<{ workspace: { accounts: Account[] } | null }>('/workspace')
      if (request === generation.current && foreground.current) setAccounts(saved.workspace?.accounts.filter(row => row.type === 'isa') ?? [])
    } catch (reason) { if (request === generation.current && foreground.current) setCatalogError(errorMessage(reason)) }
  }
  useEffect(() => { if (active) void load(); return () => { generation.current++ } }, [active])
  function loadSyntheticExample() {
    setDrafts(previous => ({ ...previous, [kind]: { ...(catalog?.verified_review ? verifiedPreviewDrafts : syntheticDrafts)[kind] } }))
    setAccount(''); setScope(previous => ({ ...previous, [kind]: false })); setDirty(true); setError(''); setResult(undefined)
  }
  function clearTemporaryInputs() {
    setDrafts({ isa: {}, pension: { income_basis: 'employment' } })
    setAccount('')
    setScope({ isa: false, pension: false })
    setResult(undefined)
    setError('')
    setDirty(false)
  }
  async function assess(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const values = Object.fromEntries(inputs[kind].map(([key]) => [key, draft[key] === undefined || draft[key] === '' ? null : Number(draft[key])]))
    setError(''); setResult(undefined); setBusy(true)
    try {
      setResult(await api<Estimate>('/tax/evaluate', 'POST', {
        kind, as_of: draft.as_of, ...values,
        ...(catalog?.verified_review ? { standard_scope_confirmed: scope[kind] } : {}),
        ...(kind === 'isa' ? { opened: draft.opened, variant: draft.variant } : { income_basis: draft.income_basis ?? 'employment' }),
      }))
    } catch (reason) { setError(errorMessage(reason)) }
    finally { setBusy(false) }
  }
  return <main className="shell hosted-shell">
    <h1>{tr("계좌 세제 검토")}</h1>
    {dirty && <p role="status">{tr("세제 검토 · 임시 입력과 결과는 이 창에서만 보관됩니다.")}</p>}
    {catalogError && <p role="alert" className="error">{tr("규칙 조회 실패 · ")}{systemText(catalogError)}</p>}
    <button className="outlined" disabled={busy} onClick={load}>{tr("세제 규칙 다시 조회")}</button>
    {dirty && <button type="button" className="outlined" disabled={busy} onClick={clearTemporaryInputs}>{tr("세제 임시 입력·결과 지우기")}</button>}
    {catalog && <p role="status">{catalog.status === 'missing_catalog' ? reasons.missing_catalog : tr("평가 가능한 연도: {0}", [...new Set(catalog.rules.filter(rule => rule.kind === kind).map(rule => rule.year))].join(', ') || tr("없음"))}
      {catalog.future_verified_years.length > 0 && tr(" · 확인일이 미래인 연도: {0}", catalog.future_verified_years.join(', '))}
      {catalog.rejected_count > 0 && tr(" · 무효·중복 규칙 {0}개 격리 (관리자 확인 필요)", catalog.rejected_count)}</p>}
    {catalog?.warnings?.length ? <p role="alert">{tr("미래 확인일 규칙 충돌 ")}{catalog.warnings.length}{tr("건 · 활성화 시 관련 규칙 격리 예정: ")}{[...new Set(catalog.warnings.map(row => row.activation_date))].join(', ')}{tr(" · 관리자 확인이 필요합니다.")}</p> : null}
    {catalog?.expiry_warnings?.filter(row => row.kind === kind).map(row => <p key={row.kind + row.effective_to} role="alert">{row.successor_from
      ? tr("세제 규칙 공백 · {0}까지만 평가할 수 있고 다음 규칙은 {1}부터입니다. 그 사이 날짜는 계산하지 않습니다.", row.effective_to, row.successor_from)
      : row.days_remaining >= 0
        ? tr("세제 규칙 만료 예정 · {0}까지만 평가할 수 있습니다. 이후 날짜는 사용할 규칙이 없어 계산하지 않습니다.", row.effective_to)
        : tr("세제 규칙 만료 · {0} 이후 날짜는 사용할 규칙이 없어 계산하지 않습니다.", row.effective_to)}</p>)}
    <ul aria-label={tr("세제 규칙 적용 기간")}>{catalog?.rules.filter(rule => rule.kind === kind && rule.effective_from && rule.effective_to).map(rule => <li key={[rule.kind, rule.version, rule.effective_from, rule.effective_to].join(':')}>{rule.year} · {rule.effective_from} ~ {rule.effective_to} · v{rule.version}</li>)}</ul>
    <section className="panel hosted-panel">
      {catalog?.synthetic || result?.synthetic
        ? <p role="status"><strong>{tr(syntheticWarning)}</strong></p>
        : <p>{tr("관리자가 확인한 적용 연도와 법령 버전으로 한도와 예상액을 계산합니다. 과세 대상 범위와 납입액은 확인한 값으로 입력하세요. 세율·공제율 bp에는 지방소득세가 포함됩니다.")}</p>}
      <div className="row-actions hosted-actions">
        <button className="outlined" aria-pressed={kind === 'isa'} disabled={busy} onClick={() => { setKind('isa'); setResult(undefined) }}>ISA</button>
        <button className="outlined" aria-pressed={kind === 'pension'} disabled={busy} onClick={() => { setKind('pension'); setResult(undefined) }}>{tr("연금저축·IRP·DC")}</button>
      </div>
      {catalog?.verified_review && <p>{tr("표시한 날짜 범위만 지원합니다. 이 범위는 법령의 최초 시행일이 아니며, 통합 은퇴 시뮬레이션에는 연결되지 않습니다.")}</p>}
      {catalog?.preview_only && <p role="status"><strong>{tr("테스트 배포입니다. 공식 규칙은 가상 사례로만 시험하고 실제 재무정보는 입력하지 마세요.")}</strong></p>}
      {(catalog?.synthetic || catalog?.preview_only) && <button type="button" className="outlined" disabled={busy} onClick={loadSyntheticExample}>{tr("합성 예제 불러오기")}</button>}
      <form className="hosted-form" onSubmit={assess}>
        <fieldset className="hosted-book" disabled={busy}>
          <label>{tr("세제 기준일")}<input name="as_of" type="date" value={draft.as_of ?? ''} onChange={event => set('as_of', event.target.value)} required /></label>
          {kind === 'isa' && <>
            {!catalog?.synthetic && !catalog?.preview_only && <>
            <label>{tr("저장한 ISA 계좌")}<select value={account} onChange={event => {
              setAccount(event.target.value)
              const selected = accounts.find(row => row.id === event.target.value)
              if (selected) { setDrafts(previous => ({ ...previous, isa: { ...previous.isa, opened: selected.opened, variant: selected.isa_variant ?? '' } })); setScope(previous => ({ ...previous, isa: false })); setDirty(true); setResult(undefined) }
            }}><option value="">{tr("직접 확인 입력")}</option>{accounts.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
            <p>{tr("장부의 저장본에서 개설일·유형만 가져옵니다. 납입액은 직접 확인해 입력하세요.")}</p>
            </>}
            <label>{tr("개설일")}<input name="opened" type="date" required value={draft.opened ?? ''} onChange={event => set('opened', event.target.value)} /></label>
            <label>{tr("확인한 ISA 가입 유형")}<select name="variant" required value={draft.variant ?? ''} onChange={event => set('variant', event.target.value)}><option value="">{tr("유형 확인 필요")}</option><option value="standard">{tr("일반형")}</option><option value="reduced">{tr("서민형·농어민형")}</option></select></label>
          </>}
          {kind === 'pension' && <label>{tr("소득 판정 기준")}<select value={draft.income_basis ?? 'employment'} onChange={event => set('income_basis', event.target.value)}><option value="employment">{tr("근로소득 총급여")}</option><option value="comprehensive">{tr("종합소득금액")}</option></select></label>}
          {kind === 'pension' && catalog?.verified_review && <p>{tr("총급여 기준은 근로소득만 있는 경우에 사용합니다. 그 외에는 합산되는 종합소득금액을 확인하세요.")}</p>}
          {kind === 'pension' && <p>{tr("공제 제외 추가 납입액은 위 두 입력에 포함하지 않은 개인 납입액입니다. 없음을 확인했으면 0원을 입력하세요. 미입력 시 전체 납입 여력을 계산하지 않습니다. 사용자 부담이 아닌 회사 납입액은 제외합니다.")}</p>}
          {kind === 'pension' && Number(draft[draft.income_basis === 'comprehensive' ? 'employment_income_krw' : 'comprehensive_income_krw']) > 0 && <p role="status">{tr("선택하지 않은 ")}{draft.income_basis === 'comprehensive' ? tr("총급여") : tr("종합소득금액")}{tr(" 입력은 이번 계산에 사용하지 않습니다.")}</p>}
          {inputs[kind].map(([field, label]) => <label key={field}>{label}{tr(" (원)")}<MoneyInput type="number" name={field}
            disabled={kind === 'pension' && (field === 'employment_income_krw' && draft.income_basis === 'comprehensive' || field === 'comprehensive_income_krw' && draft.income_basis !== 'comprehensive')}
            value={draft[field] ?? ''} onValueChange={raw => set(field, raw)} required={!['employment_income_krw', 'comprehensive_income_krw', 'non_credit_pension_paid_krw'].includes(field)}
            min={field === 'eligible_net_gain_krw' ? -100_000_000_000 : 0} max={100_000_000_000} /></label>)}
          {catalog?.verified_review && <label><input type="checkbox" checked={scope[kind]} onChange={event => {
            setScope(previous => ({ ...previous, [kind]: event.target.checked })); setDirty(true); setResult(undefined)
          }} />{kind === 'isa'
            ? tr("일반 ISA(조특법 제91조의18)입니다. 금융기관이 확인한 최초 계약일·유형·이월 한도·세법상 순손익을 입력했으며 생산적금융 ISA·청년 특례 등 특례와 총한도 차감 대상이 아닙니다.")
            : tr("거주자의 일반 개인 납입입니다. 청년 퇴직연금 특례·이연 퇴직금·회사 부담금·계좌 이전·ISA 전환·추가납입 특례를 포함하지 않습니다.")}</label>}
          <button className="primary" disabled={busy}>{tr("세제 예상액 계산")}</button>
        </fieldset>
      </form>
      {error && <p role="alert" className="error">{systemText(error)}</p>}
      {result?.status === 'needs_rule' && <p role="status"><span>{result.reason === 'ordinary_scope_unconfirmed' || result.reason === 'isa_leap_term_unavailable'
        ? tr("입력 범위 확인 필요") : result.year + tr(result.synthetic ? "년 입력 날짜에 사용할 합성 규칙이 없습니다." : "년 입력 날짜에 사용할 검증된 규칙이 없습니다.")}</span>{result.reason && ' · ' + (reasons[result.reason] ?? tr("관리자 확인이 필요합니다."))}</p>}
      {result?.rule && <div role="status">
        {typeof result.remaining_contribution_krw === 'number' ? <p>{tr("남은 납입액 ")}{won(result.remaining_contribution_krw)}</p> : <p>{tr("전체 납입 여력 · 공제 제외 납입액 확인 필요")}</p>}
        {result.contribution_total_known !== undefined && <p>{tr("공제 제외 납입액 · ")}{typeof result.non_credit_pension_paid_krw === 'number' ? won(result.non_credit_pension_paid_krw) : tr("미확인")}</p>}
        {result.ignored_income_fields?.length ? <p>{tr("선택한 소득 기준 외 입력은 계산에서 제외했습니다.")}</p> : null}
        {result.earliest_exit && <p>{tr("의무기간 기준일 ")}{result.earliest_exit} · {result.term_met ? tr("기간 충족") : tr("기간 미충족")}</p>}
        {typeof result.estimated_tax_krw === 'number' && <p>{tr("예상 세액 ")}{won(result.estimated_tax_krw)}</p>}
        {typeof result.eligible_credit_base_krw === 'number' && <p>{tr("공제 대상 납입액 ")}{won(result.eligible_credit_base_krw)} · {typeof result.estimated_credit_krw === 'number' ? tr(result.rule.sources ? "산출세액 한도 적용 전 공제 추정액 " : "예상 공제액 ") + won(result.estimated_credit_krw) : tr("소득 입력 필요")}</p>}
        {result.income_required && <p>{tr("총급여 또는 종합소득금액을 확인해 입력하세요. 0원·미입력에는 최대 공제율을 적용하지 않습니다.")}</p>}
        {Object.entries(result.excess ?? {}).filter(([, value]) => value > 0).map(([field, value]) => <p key={field}>{tr("한도 초과 · ")}{excessNames[field] ?? field} {won(value)}</p>)}
        <p>{tr("규칙 ")}{result.rule.id} v{result.rule.version}{!result.synthetic && <>{tr(" · 확인일 ")}{result.rule.verified_at}{' '}{result.rule.sources
          ? <>{result.rule.legal_basis} · {result.rule.effective_from} ~ {result.rule.effective_to}</>
          : <a href={result.rule.official_source} target="_blank" rel="noreferrer">{result.rule.legal_basis}</a>}</>}</p>
      </div>}
      {result?.rule?.sources && <ul aria-label={tr("법령 및 공식 안내")}>
        {result.rule.sources.map(source => <li key={source.url}><a href={source.url} target="_blank" rel="noreferrer">{tr(source.label)}</a></li>)}
      </ul>}
      <p>{tr("추정치이며 실제 세액·공제액을 보장하지 않습니다. 세무 자문이 아닙니다. 의무기간 미충족 해지 시 추징이 발생할 수 있습니다.")}</p>
      <p>{tr("제외 범위: 거래 이력 기반 자동 납입 계산, ISA 연금 전환, 생산적금융 ISA·청년 특례, 청년도약·청약·일반계좌, 금융소득종합과세, 수령·해지의 전체 과세 계산.")}</p>
    </section>
  </main>
}
