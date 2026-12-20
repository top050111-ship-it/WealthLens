import { useState } from 'react'
import { api, errorMessage } from './hostedApi'
import { useHostedStatus } from './hostedState'

type Estimate = {
  status: 'needs_rule' | 'estimated', year?: number,
  rule?: { id: string, version: string, official_source: string, legal_basis: string, verified_at: string },
  remaining_contribution_krw?: number, earliest_exit?: string, term_met?: boolean, estimated_tax_krw?: number | null,
  eligible_credit_base_krw?: number, estimated_credit_krw?: number,
}
const inputs = {
  isa: [['paid_current_krw', '올해 납입액'], ['lifetime_paid_krw', '전체 납입액'],
    ['eligible_carry_krw', '확인한 이월 한도'], ['eligible_net_gain_krw', '과세 대상 손익 통산액']],
  pension: [['employment_income_krw', '총급여'], ['pension_paid_krw', '올해 연금저축 납입액'],
    ['other_eligible_pension_paid_krw', '올해 IRP·DC의 공제 대상 추가 납입액']],
}
const won = (amount: number) => amount.toLocaleString('ko-KR') + '원'

export default function HostedTax() {
  const [kind, setKind] = useState<'isa' | 'pension'>('isa')
  const [result, setResult] = useState<Estimate>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [dirty, setDirty] = useState(false)
  useHostedStatus('tax', dirty, busy)
  async function assess(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const values = Object.fromEntries(inputs[kind].map(([key]) => [key, Number(form.get(key))]))
    setError('')
    setResult(undefined)
    setBusy(true)
    try {
      setResult(await api<Estimate>('/tax/evaluate', 'POST', {
        kind, as_of: form.get('as_of'), ...values,
        ...(kind === 'isa' ? { opened: form.get('opened'), variant: form.get('variant') } : {}),
      }))
    } catch (reason) { setError(errorMessage(reason)) }
    finally { setBusy(false) }
  }
  return <main className="shell hosted-shell">
    <h1>계좌 세제 검토</h1>
    {dirty && <p role="status">세제 검토 · 임시 입력과 결과는 이 창에서만 보관됩니다.</p>}
    <section className="panel hosted-panel">
      <p>관리자가 확인한 적용 연도와 법령 버전으로 한도와 예상액을 계산합니다. 과세 대상 범위와 납입액은 확인한 값으로 입력하세요.</p>
      <div className="row-actions hosted-actions">
        <button className="outlined" aria-pressed={kind === 'isa'} disabled={busy} onClick={() => { setKind('isa'); setResult(undefined) }}>ISA</button>
        <button className="outlined" aria-pressed={kind === 'pension'} disabled={busy} onClick={() => { setKind('pension'); setResult(undefined) }}>연금저축·IRP·DC</button>
      </div>
      <form className="hosted-form" onSubmit={assess} key={kind} onChange={() => setDirty(true)}>
        <fieldset className="hosted-book" disabled={busy}>
        <label>세제 기준일<input name="as_of" type="date" required /></label>
        {kind === 'isa' && <>
          <label>개설일<input name="opened" type="date" required /></label>
          <label>확인한 ISA 가입 유형<select name="variant"><option value="standard">일반형</option><option value="reduced">서민형·농어민형</option></select></label>
        </>}
        {inputs[kind].map(([field, label]) => <label key={field}>{label} (원)<input type="number"
          name={field} required min={field === 'eligible_net_gain_krw' ? -100_000_000_000 : 0} max={100_000_000_000} /></label>)}
        <button className="primary" disabled={busy}>세제 예상액 계산</button>
        </fieldset>
      </form>
      {error && <p role="alert" className="error">{error}</p>}
      {result?.status === 'needs_rule' && <p role="status">{result.year}년에 사용할 검증된 규칙이 없습니다.</p>}
      {result?.rule && <div role="status">
        <p>남은 납입액 {won(result.remaining_contribution_krw!)}</p>
        {result.earliest_exit && <p>의무기간 기준일 {result.earliest_exit} · {result.term_met ? '기간 충족' : '기간 미충족'}</p>}
        {typeof result.estimated_tax_krw === 'number' && <p>예상 세액 {won(result.estimated_tax_krw)}</p>}
        {typeof result.eligible_credit_base_krw === 'number' && <p>공제 대상 납입액 {won(result.eligible_credit_base_krw)} · 예상 공제액 {won(result.estimated_credit_krw!)}</p>}
        <p>규칙 {result.rule.id} v{result.rule.version} · 확인일 {result.rule.verified_at}{' '}
          <a href={result.rule.official_source} target="_blank" rel="noreferrer">{result.rule.legal_basis}</a></p>
      </div>}
    </section>
  </main>
}
