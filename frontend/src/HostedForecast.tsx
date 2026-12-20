import { useEffect, useRef, useState } from 'react'
import { api, errorMessage } from './hostedApi'
import { useHostedStatus } from './hostedState'

const states = { queued: '대기', running: '계산 중', completed: '완료', failed: '계산 실패', cancelled: '취소됨' }
type Interval = { p10: number, p25: number, p50: number, p75: number, p90: number }
type Result = {
  version: number, seed: number, paths: number, fully_funded_paths: number
  goal: Interval & { month: number, target_krw: number, reached_paths: number }
  distribution: (Interval & { year: number })[]
}
type Listing = { id: string, state: keyof typeof states, submitted_at: string }
type Job = Listing & { result: Result | null }
const presetNames = { conservative: '보수 예제', reference: '기준 예제', aggressive: '공격 예제' }
const parameters = {
  conservative: [250, 800, 300, 200],
  reference: [500, 1500, 300, 400],
  aggressive: [650, 2200, 350, 500],
}
const won = (n: number) => n.toLocaleString('ko-KR') + '원'
const percentage = (n: number, total: number) => (100 * n / total).toFixed(1) + '%'
const pretty = (value: object) => JSON.stringify(value, null, 2)

function preset(choice: keyof typeof presetNames) {
  const [stockReturn, stockRisk, bondReturn, bondRisk] = parameters[choice]
  return {
    version: 1, paths: 2000, seed: 714091, years: 20, inflation_bps: 200, rebalance: 'annual',
    assets: [
      { label: '주식형', initial_krw: 50_000_000, monthly_saving_krw: 400_000,
        annual_return_bps: stockReturn, annual_volatility_bps: stockRisk },
      { label: '채권형', initial_krw: 30_000_000, monthly_saving_krw: 200_000,
        annual_return_bps: bondReturn, annual_volatility_bps: bondRisk },
    ],
    correlations_bps: [[10_000, 2500], [2500, 10_000]],
    cashflows: [{ label: '예정 지출', starts: 120, ends: 120, amount_krw: -10_000_000 }],
    goal: { month: 240, target_krw: 280_000_000 },
  }
}

function ResultView({ job, comparison }: { job: Job, comparison?: Job }) {
  const result = job.result
  if (!result) return <p role="status">{states[job.state]}</p>
  return <>
    <p>모델 v{result.version} · 시드 {result.seed} · {result.paths.toLocaleString('ko-KR')}경로 · 현재 구매력 원화</p>
    <p>{result.goal.month}개월 목표 달성 {percentage(result.goal.reached_paths, result.paths)}
      {' · '}전체 지출 충당 {percentage(result.fully_funded_paths, result.paths)}
      {' · '}목표 시점 중앙값 {won(result.goal.p50)}</p>
    {comparison?.result && <p>비교 작업 · 목표 {comparison.result.goal.month}개월 {won(comparison.result.goal.target_krw)}
      {' · '}달성 {percentage(comparison.result.goal.reached_paths, comparison.result.paths)}
      {' · '}목표 시점 중앙값 {won(comparison.result.goal.p50)}</p>}
    <div className="table-wrap" tabIndex={0}><table aria-label="다자산 전망 분포">
      <thead><tr><th scope="col">연차</th><th scope="col">P10</th><th scope="col">P25</th><th scope="col">P50</th>
        <th scope="col">P75</th><th scope="col">P90</th>{comparison?.result && <th scope="col">비교 P50</th>}</tr></thead>
      <tbody>{result.distribution.map(point => <tr key={point.year}>
        <th scope="row">{point.year}</th><td>{won(point.p10)}</td><td>{won(point.p25)}</td>
        <td>{won(point.p50)}</td><td>{won(point.p75)}</td><td>{won(point.p90)}</td>
        {comparison?.result && <td>{comparison.result.distribution[point.year] ? won(comparison.result.distribution[point.year].p50) : '—'}</td>}
      </tr>)}</tbody>
    </table></div>
  </>
}

export default function HostedForecast({ active = true }: { active?: boolean }) {
  const [input, setInput] = useState(() => pretty(preset('reference')))
  const [savedInput, setSavedInput] = useState(input)
  const [jobs, setJobs] = useState<Listing[]>([])
  const [job, setJob] = useState<Job>()
  const [comparison, setComparison] = useState<Job>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [visible, setVisible] = useState(document.visibilityState !== 'hidden')
  const foreground = useRef(active && visible)
  foreground.current = active && visible
  const notify = useHostedStatus('forecast', input !== savedInput, busy)
  const currentId = job?.id
  const currentState = job?.state

  async function list() {
    if (!foreground.current) return
    try { setJobs(await api<Listing[]>('/forecasts')) }
    catch (reason) { setError(errorMessage(reason)) }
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
    const interval = setInterval(async () => {
      if (!foreground.current) return
      try {
        const next = await api<Job>('/forecasts/' + currentId)
        if (!cancelled) {
          setJob(previous => previous?.id === next.id ? next : previous)
          if (next.state !== currentState) void list()
        }
      } catch (reason) {
        if (!cancelled) setError(errorMessage(reason))
        clearInterval(interval)
      }
    }, 1500)
    return () => { cancelled = true; clearInterval(interval) }
  }, [active, visible, currentId, currentState])

  async function submit(adjustment = 0) {
    setError('')
    setBusy(true)
    try {
      const plan: ReturnType<typeof preset> = JSON.parse(input)
      if (adjustment) {
        if (!Array.isArray(plan.assets)) throw new SyntaxError()
        plan.assets = plan.assets.map(asset => asset.annual_volatility_bps > 0
          ? { ...asset, annual_return_bps: asset.annual_return_bps + adjustment } : asset)
      }
      if (adjustment && job?.result) setComparison(job)
      setJob(await api<Job>('/forecasts', 'POST', plan))
      if (!adjustment) setSavedInput(input)
      notify?.('전망 요청을 저장했습니다.')
      await list()
    } catch (reason) {
      setError(reason instanceof SyntaxError ? '전망 입력 JSON을 확인하세요.' : errorMessage(reason))
    } finally { setBusy(false) }
  }

  async function select(id: string, compare = false) {
    setBusy(true)
    try {
      const selection = await api<Job>('/forecasts/' + id)
      if (compare) setComparison(selection)
      else setJob(selection)
    } catch (reason) { setError(errorMessage(reason)) }
    finally { setBusy(false) }
  }

  async function cancel() {
    if (!job) return
    setBusy(true)
    try { setJob(await api<Job>('/forecasts/' + job.id + '/cancel', 'POST')); await list() }
    catch (reason) { setError(errorMessage(reason)) }
    finally { setBusy(false) }
  }

  async function remove() {
    if (!job || !window.confirm('이 전망 작업을 삭제할까요?')) return
    setBusy(true)
    try {
      await api('/forecasts/' + job.id, 'DELETE')
      if (comparison?.id === job.id) setComparison(undefined)
      setJob(undefined)
      await list()
    } catch (reason) { setError(errorMessage(reason)) }
    finally { setBusy(false) }
  }

  return <main className="shell hosted-shell">
    <h1>다자산 전망</h1>
    {input !== savedInput && <p role="status">전망 · 저장되지 않은 변경이 있습니다.</p>}
    <fieldset className="hosted-book" disabled={busy}>
    <section className="panel hosted-panel">
      <p>가상 수익률과 변동성 예제입니다. 상관·수익률·변동성은 bp(100bp=1%), 금액은 현재 구매력의 원, 현금흐름과 목표 시점은 시작 후 월입니다.</p>
      <div className="row-actions hosted-actions">
        {(Object.keys(presetNames) as (keyof typeof presetNames)[]).map(mode => <button key={mode} className="outlined"
          onClick={() => {
            const next = pretty(preset(mode))
            if (input !== savedInput && next !== input && !window.confirm('미저장 전망 입력을 예제로 교체할까요?')) return
            setInput(next)
          }}>{presetNames[mode]}</button>)}
      </div>
      <div className="hosted-form">
        <label>자산군·상관·현금흐름 JSON<textarea rows={14} value={input} onChange={event => setInput(event.target.value)} /></label>
      </div>
      <div className="row-actions hosted-actions">
        <button className="primary" disabled={busy} onClick={() => submit()}>전망 실행</button>
        <button className="outlined" disabled={busy} onClick={() => submit(-100)}>위험 자산 수익률 −1%p</button>
        <button className="outlined" disabled={busy} onClick={() => submit(100)}>위험 자산 수익률 +1%p</button>
      </div>
    </section>
    {error && <p className="error" role="alert">{error}</p>}
    <section className="panel hosted-panel">
      <h2>전망 결과</h2>
      {job ? <>
        <ResultView job={job} comparison={comparison} />
        <div className="row-actions hosted-actions">
          {(job.state === 'running' || job.state === 'queued') && <button onClick={cancel}>작업 취소</button>}
          <button onClick={remove}>선택한 작업 삭제</button>
        </div>
      </> : <p>전망을 요청하거나 저장된 작업을 선택하세요.</p>}
      <ul className="hosted-records">{jobs.map(row => <li key={row.id}>
        <span>{new Date(row.submitted_at).toLocaleString('ko-KR')} · {states[row.state]}</span>
        <div className="row-actions"><button onClick={() => select(row.id)}>열기</button>
          {row.state === 'completed' && <button onClick={() => select(row.id, true)}>비교로 지정</button>}</div>
      </li>)}</ul>
      <p>결과는 명시한 입력에서 계산한 분포입니다. 운용 수수료와 세금은 포함하지 않습니다.</p>
    </section>
    </fieldset>
  </main>
}
