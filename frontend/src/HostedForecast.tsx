import {currency,language} from './i18n'
import {systemText} from './systemText'
import { localized, localeTag, t as tr } from './i18n'
import { useEffect, useRef, useState } from 'react'
import { api, errorMessage } from './hostedApi'
import { useHostedStatus } from './hostedState'
import P1Planner from './P1Planner'
import type { Plan, Context } from './p1Types'
import { won as formatWon, reasonLabel } from './p1Types'
import { downloadJson } from './download'

const states = localized({ queued: '대기', running: '계산 중', completed: '완료', failed: '계산 실패', cancelled: '취소됨' })
type Interval = { p10: number, p25: number, p50: number, p75: number, p90: number }
type Result = {
  version: number, seed: number, paths: number, fully_funded_paths: number, correlation_adjusted?: boolean, allocation_basis?: string
  goal: Interval & { month: number, target_krw: number, reached_paths: number }
  distribution: (Interval & { year: number })[]
}
type Listing = { input_version?: string, id: string, state: keyof typeof states, submitted_at: string }
type Job = Listing & { result: Result | null, input?: Plan, cached?: boolean, failure_reason?: string | null }
const presetNames = localized({ conservative: '보수 예제', reference: '기준 예제', aggressive: '공격 예제' })
const parameters = {
  conservative: [250, 800, 300, 200],
  reference: [500, 1500, 300, 400],
  aggressive: [650, 2200, 350, 500],
}
const won = (n: number) => (language()==='en'?currency(n):n.toLocaleString(localeTag()) + tr("원"))
export const percentage = (n: number, total: number) => {
  const rounded = (100 * n / total).toFixed(1)
  return (n > 0 && rounded === '0.0' ? '<0.1' : n < total && rounded === '100.0' ? '>99.9' : rounded) + '%'
}
const pretty = (value: object) => JSON.stringify(value, null, 2)

function preset(choice: keyof typeof presetNames) {
  const [stockReturn, stockRisk, bondReturn, bondRisk] = parameters[choice]
  return {
    version: 1, paths: 2000, seed: 714091, years: 20, inflation_bps: 200, rebalance: 'annual',
    assets: [
      { label: tr("주식형"), target_weight_bps: 6250, initial_krw: 50_000_000, monthly_saving_krw: 400_000,
        annual_return_bps: stockReturn, annual_volatility_bps: stockRisk },
      { label: tr("채권형"), target_weight_bps: 3750, initial_krw: 30_000_000, monthly_saving_krw: 200_000,
        annual_return_bps: bondReturn, annual_volatility_bps: bondRisk },
    ],
    correlations_bps: [[10_000, 2500], [2500, 10_000]],
    cashflows: [{ label: tr("예정 지출"), starts: 120, ends: 120, amount_krw: -10_000_000 }],
    goal: { month: 240, target_krw: 280_000_000 },
  }
}

function signature(input: unknown): string {
  const canonical = (value: unknown): unknown => {
    if (Array.isArray(value)) return value.map(canonical)
    if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).filter(([, val]) => val !== null).sort(([a], [b]) => a.localeCompare(b)).map(([key, val]) => [key, canonical(val)]))
    return value
  }
  try { const value = typeof input === 'string' ? JSON.parse(input) : input; return JSON.stringify(canonical({ cashflows: [], rebalance: 'none', ...value })) }
  catch { return 'invalid' }
}
const failures: Record<string, string> = localized({ deadline: '계산 시간 제한', cancelled: '요청 취소', validation: '입력 검증 실패', error: '계산 오류', worker_lost: '워커 반복 중단으로 격리됨' })

function ResultView({ job, comparison }: { job: Job, comparison?: Job }) {
  const result = job.result
  if (!result) return <p role="status">{states[job.state]}{job.failure_reason && ' · ' + (failures[job.failure_reason] ?? tr("처리 오류"))}{job.failure_reason === 'deadline' && tr(" · 같은 입력을 다시 제출해도 실패할 수 있습니다.")}</p>
  return <>
    {job.input?.input_context && <Provenance plan={job.input}/>}
    <p>{tr("모델 v")}{result.version}{tr(" · 시드 ")}{result.seed} · {result.paths.toLocaleString(localeTag())}{tr("경로 · 현재 구매력 원화")}</p>
    <p>{job.input?.input_context ? <>{tr("은퇴 지출 충당 실패 ")}{percentage(result.paths-result.fully_funded_paths,result.paths)} ({result.paths-result.fully_funded_paths}/{result.paths})</> : <>{result.goal.month}{tr("개월 목표 달성 ")}{percentage(result.goal.reached_paths, result.paths)} ({result.goal.reached_paths}/{result.paths})</>}
      {' · '}{tr("전체 지출 충당 ")}{percentage(result.fully_funded_paths, result.paths)} ({result.fully_funded_paths}/{result.paths})
      {' · '}{tr("목표 시점 중앙값 ")}{won(result.goal.p50)}</p>
    {comparison?.result && <p>{tr("비교 작업 · 목표 ")}{comparison.result.goal.month}{tr("개월 ")}{won(comparison.result.goal.target_krw)}
      {' · '}{tr("달성 ")}{percentage(comparison.result.goal.reached_paths, comparison.result.paths)}
      {' '}({comparison.result.goal.reached_paths}/{comparison.result.paths})
      {' · '}{tr("목표 시점 중앙값 ")}{won(comparison.result.goal.p50)}</p>}
    {result.correlation_adjusted && <p role="status">{tr("bp 반올림 오차 범위의 상관 행렬을 PSD로 보정하고 충격 분산을 1로 정규화했습니다.")}</p>}
    <p>{tr("표본 오차가 있습니다. 비율의 최대 표준오차는 약 ")}{(50 / Math.sqrt(result.paths)).toFixed(2)}{tr("%p입니다.")}</p>
    <div className="table-wrap" tabIndex={0}><table aria-label={tr("다자산 전망 분포")}>
      <thead><tr><th scope="col">{tr("연차")}</th><th scope="col">P10</th><th scope="col">P25</th><th scope="col">P50</th>
        <th scope="col">P75</th><th scope="col">P90</th>{comparison?.result && <th scope="col">{tr("비교 P50")}</th>}</tr></thead>
      <tbody>{result.distribution.map(point => <tr key={point.year}>
        <th scope="row">{point.year}</th><td>{won(point.p10)}</td><td>{won(point.p25)}</td>
        <td>{won(point.p50)}</td><td>{won(point.p75)}</td><td>{won(point.p90)}</td>
        {comparison?.result && <td>{comparison.result.distribution[point.year] ? won(comparison.result.distribution[point.year].p50) : '—'}</td>}
      </tr>)}</tbody>
    </table></div>
  </>
}

export default function HostedForecast({ active = true }: { active?: boolean }) {
  const [plannerOpen,setPlannerOpen] = useState(false)
  const [plannerVisited,setPlannerVisited] = useState(false)
  const [plannerDirty,setPlannerDirty] = useState(false)
  const [input, setInput] = useState(() => pretty(preset('reference')))
  const [savedInput, setSavedInput] = useState(input)
  const [jobs, setJobs] = useState<Listing[]>([])
  const [job, setJob] = useState<Job>()
  const [comparison, setComparison] = useState<Job>()
  const [error, setError] = useState('')
  const [pollError, setPollError] = useState('')
  const [sensitivityNotice, setSensitivityNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const listGeneration = useRef(0)
  const operation = useRef(0)
  const operationBusy = useRef(false)
  const [clock, setClock] = useState(Date.now())
  const [visible, setVisible] = useState(document.visibilityState !== 'hidden')
  const foreground = useRef(active && visible)
  foreground.current = active && visible
  const notify = useHostedStatus('forecast', input !== savedInput || plannerDirty, busy)
  const currentId = job?.id
  const currentState = job?.state

  async function list() {
    if (!foreground.current) return
    const generation = ++listGeneration.current
    try { const next = await api<Listing[]>('/forecasts'); if (generation === listGeneration.current && foreground.current) setJobs(next.filter(j=>j.input_version!=='2')) }
    catch (reason) { if (generation === listGeneration.current && foreground.current) setError(errorMessage(reason)) }
  }
  useEffect(() => {
    const changed = () => setVisible(document.visibilityState !== 'hidden')
    document.addEventListener('visibilitychange', changed)
    return () => document.removeEventListener('visibilitychange', changed)
  }, [])
  useEffect(() => { if (active && visible) void list() }, [active, visible])
  useEffect(() => {
    if (!active || !visible || !currentId || (currentState !== 'queued' && currentState !== 'running')) return
    let cancelled = false
    let inFlight = false
    const interval = setInterval(async () => {
      if (!foreground.current || operationBusy.current || inFlight) return
      inFlight = true
      const generation = operation.current
      setClock(Date.now())
      try {
        const next = await api<Job>('/forecasts/' + currentId)
        if (!cancelled && generation === operation.current) {
          setPollError('')
          setJob(previous => previous?.id === next.id ? { ...next, cached: previous.cached } : previous)
          if (next.state !== currentState) void list()
        }
      } catch (reason) {
        if (!cancelled && generation === operation.current) setPollError(errorMessage(reason))
      } finally { inFlight = false }
    }, 1500)
    return () => { cancelled = true; clearInterval(interval) }
  }, [active, visible, currentId, currentState])

  async function perform(work: () => Promise<void>) {
    if (operationBusy.current) return
    operationBusy.current = true; operation.current++
    setBusy(true); setError('')
    try { await work() }
    catch (reason) { setError(reason instanceof SyntaxError ? tr("전망 입력 JSON을 확인하세요.") : errorMessage(reason)) }
    finally { operationBusy.current = false; setBusy(false) }
  }
  async function submit(adjustment = 0) {
    setSensitivityNotice('')
    await perform(async () => {
      if (adjustment && !job?.input) throw new Error(tr("원본 입력이 있는 작업을 선택하세요."))
      const plan: Plan = adjustment ? structuredClone(job!.input!) : JSON.parse(input)
      if (adjustment) {
        if (!Array.isArray(plan.assets)) throw new SyntaxError()
        let clamped = false
        plan.assets = plan.assets.map(asset => {
          if (asset.annual_volatility_bps <= 0) return asset
          const requested = asset.annual_return_bps + adjustment
          const annual_return_bps = Math.max(plan.assumption_set ? -2000 : -9500, Math.min(plan.assumption_set ? 3000 : 10000, requested))
          clamped ||= requested !== annual_return_bps
          return { ...asset, annual_return_bps }
        })
        if (clamped) setSensitivityNotice(plan.assumption_set ? tr("민감도 수익률을 상한 3000bp·하한 -2000bp 범위로 조정했습니다.") : tr("민감도 수익률을 상한 10000bp·하한 -9500bp 범위로 조정했습니다."))
      }
      const next = await api<Job>('/forecasts', 'POST', plan)
      if (adjustment && job?.result) setComparison(job)
      setJob({ ...next, input: next.input ?? plan })
      if (!adjustment) setSavedInput(input)
      notify?.(tr("전망 요청을 저장했습니다.")); await list()
    })
  }
  async function select(id: string, compare = false) {
    await perform(async () => {
      const selection = await api<Job>('/forecasts/' + id)
      if (compare) setComparison(selection); else { setJob(selection); setPollError('') }
    })
  }
  async function cancel() {
    if (!job) return
    await perform(async () => { setJob(await api<Job>('/forecasts/' + job.id + '/cancel', 'POST')); await list() })
  }
  async function remove() {
    if (operationBusy.current || !job || !window.confirm(tr("전망 {0} · {1} 작업을 삭제할까요?", job.id, job.submitted_at))) return
    await perform(async () => {
      await api('/forecasts/' + job.id, 'DELETE')
      if (comparison?.id === job.id) setComparison(undefined)
      setJob(undefined); await list()
    })
  }

  return <main className="shell hosted-shell">
    <h1>{tr("다자산 전망")}</h1>
    <button onClick={()=>{setPlannerVisited(true);setPlannerOpen(value=>!value)}}>{plannerOpen?tr("간편·상세 입력 접기"):tr("간편·상세 입력 열기")}</button>
    {plannerVisited && <div hidden={!plannerOpen}><P1Planner onDirty={setPlannerDirty} onPlan={plan=>{setInput(pretty(plan));setSensitivityNotice(tr("자산군 입력을 연결했습니다. 전망 실행으로 계산하세요."))}}/></div>}
    {input !== savedInput && <p role="status">{tr("전망 · 저장되지 않은 변경이 있습니다.")}</p>}
    <fieldset className="hosted-book" disabled={busy}>
    <section className="panel hosted-panel">
      <p>{tr("가상 수익률과 변동성 예제입니다. 수익률은 산술 기대·명목 기준입니다. 상관·수익률·변동성은 bp(100bp=1%), 금액은 현재 구매력의 원, 현금흐름과 목표 시점은 시작 후 월입니다.")}</p>
      <div className="row-actions hosted-actions">
        {(Object.keys(presetNames) as (keyof typeof presetNames)[]).map(mode => <button key={mode} className="outlined"
          onClick={() => {
            const next = pretty(preset(mode))
            if (input !== savedInput && next !== input && !window.confirm(tr("미저장 전망 입력을 예제로 교체할까요?"))) return
            setInput(next)
          }}>{presetNames[mode]}</button>)}
      </div>
      <p>{tr("자산군별 target_weight_bps 합계 10000을 목표 비중으로 사용합니다. 생략하면 초기 잔액 비중으로 연말 리밸런싱합니다. 양수 현금흐름의 allocation_bps를 생략하면 첫 자산군에만 들어가므로 순서에 영향을 받습니다. 음수 지출은 잔액 비중으로 충당합니다.")}</p>
      <div className="hosted-form">
        <label>{tr("자산군·상관·현금흐름 JSON")}<textarea rows={14} value={input} onChange={event => setInput(event.target.value)} /></label>
      </div>
      <div className="row-actions hosted-actions">
        <button className="primary" disabled={busy} onClick={() => submit()}>{tr("전망 실행")}</button>
        <button className="outlined" disabled={busy || !job?.result || !job.input} onClick={() => submit(-100)}>{tr("위험 자산 수익률 −1%p")}</button>
        <button className="outlined" disabled={busy || !job?.result || !job.input} onClick={() => submit(100)}>{tr("위험 자산 수익률 +1%p")}</button>
      </div>
    </section>
    {error && <p className="error" role="alert">{systemText(error)}</p>}
    {sensitivityNotice && <p role="status">{systemText(sensitivityNotice)}</p>}
    <section className="panel hosted-panel">
      <h2>{tr("전망 결과")}</h2>
      {job ? <>
        {pollError && <p role="alert">{tr("전망 조회 실패 · ")}{systemText(pollError)}{tr(" · 자동으로 다시 조회합니다. 수동 새로고침도 사용할 수 있습니다.")}</p>}
        <p>{tr("작업 ")}{job.id}{tr(" · 제출 ")}{job.submitted_at ? new Date(job.submitted_at).toLocaleString(localeTag()) : tr("시각 확인 필요")} · {job.cached ? tr("캐시 결과 재사용") : tr("저장 작업")}
          {job.input && tr(" · {0}자산군 · {1}년 · {2}경로", job.input.assets.length, job.input.years, job.input.paths)}</p>
        {job.input && signature(input) !== signature(job.input) && <p role="status">{tr("입력이 바뀌었습니다. 아래 결과는 선택 작업의 이전 입력 기준입니다. 민감도는 선택 작업의 원본 입력으로 계산합니다.")}</p>}
        {job.state === 'queued' && clock - Date.parse(job.submitted_at) > 60000 && <p role="status">{tr("대기가 길어지고 있습니다. 전망 워커의 실행 상태를 확인하세요.")}</p>}
        <ResultView job={job} comparison={comparison} />
        <div className="row-actions hosted-actions">
          <button onClick={() => select(job.id)}>{tr("선택 작업 새로고침")}</button>
          {(job.state === 'running' || job.state === 'queued') && <button onClick={cancel}>{tr("작업 취소")}</button>}
          <button onClick={()=>{setBusy(true);void api('/audit/client-export','POST',{kind:'forecast'}).then(()=>downloadJson('wealthlens-forecast.json',JSON.stringify({input:job.input,result:job.result,metadata:{exported_at:new Date().toISOString(),app_version:'0.1.0'}}))).catch(e=>setError(errorMessage(e))).finally(()=>setBusy(false))}}>{tr("선택 전망 내보내기")}</button>
          <button onClick={remove}>{tr("선택한 작업 삭제")}</button>
        </div>
      </> : <p>{tr("전망을 요청하거나 저장된 작업을 선택하세요.")}</p>}
      <ul className="hosted-records">{jobs.map(row => <li key={row.id}>
        <span>{new Date(row.submitted_at).toLocaleString(localeTag())} · {states[row.state]}</span>
        <div className="row-actions"><button onClick={() => select(row.id)}>{tr("열기")}</button>
          {row.state === 'completed' && <button onClick={() => select(row.id, true)}>{tr("비교로 지정")}</button>}</div>
      </li>)}</ul>
      <p>{tr("지출 충당에 실패한 뒤에도 적립으로 잔액이 회복될 수 있습니다. 전체 지출 충당 비율은 과거 실패를 계속 기억합니다. 은퇴 계산기는 첫 지출 실패 시 해당 경로를 멈춥니다. 결과는 명시한 입력에서 계산한 분포입니다. 운용 수수료와 세금은 포함하지 않습니다.")}</p>
    </section>
    </fieldset>
  </main>
}


function Provenance({plan}:{plan:Plan}) {
  const [changed,setChanged]=useState(false)
  const ctx=plan.input_context as Context
  useEffect(()=>{if(!ctx.ledger_revision)return;let active=true;const check=()=>{api<{revision:string|null}>('/workspace').then(saved=>{if(active)setChanged(saved.revision!==ctx.ledger_revision)}).catch(()=>{})};check();window.addEventListener('focus',check);window.addEventListener('wealthlens:workspace-saved',check);return()=>{active=false;window.removeEventListener('focus',check);window.removeEventListener('wealthlens:workspace-saved',check)}},[ctx.ledger_revision])
  return <section aria-label={tr("전망 입력 근거")}><p>{tr("가정 세트 ")}{plan.assumption_set?.id} / {plan.assumption_set?.version}{tr(" · 기준일 ")}{ctx.ledger_as_of}{tr(" · 장부 리비전 ")}{ctx.ledger_revision??tr("미저장 초안")} · {ctx.ledger_is_draft?tr("미저장 초안의 입력 복사본"):tr("저장 장부의 입력 복사본")}{tr(" · 세전 · ")}{ctx.tax_status} · {ctx.cost_basis_status}</p>{changed&&<p role="status">{tr("입력 변경됨 · 장부 리비전이 바뀌었습니다. 이 결과는 고정한 이전 입력 기준입니다.")}</p>}{ctx.warnings.map((warning,i)=><p key={i} role="alert">{systemText(warning)}</p>)}<p>{tr("제외 금액 ")}{formatWon(ctx.excluded.reduce((sum,row)=>sum+(row.value_krw??0),0))}{tr(" · 부채 준비금 ")}{formatWon(ctx.debt_reserve_krw)}</p><ul>{ctx.excluded.map((row,i)=><li key={i}>{formatWon(row.value_krw)} · {row.reasons.map(r=>reasonLabel[r]??r).join(', ')}</li>)}</ul><p>{tr("사용 기대수익·변동성: ")}{plan.assets.map(a=>`${a.label} ${a.annual_return_bps/100}% / ${a.annual_volatility_bps/100}%`).join(' · ')}{tr(" · 물가 ")}{plan.inflation_bps/100}{tr("% · 입력 보수 차감, 세금 정산 미포함.")}</p></section>
}
