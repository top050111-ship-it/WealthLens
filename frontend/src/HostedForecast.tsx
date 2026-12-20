import { useEffect, useRef, useState } from 'react'
import { api, errorMessage } from './hostedApi'
import { useHostedStatus } from './hostedState'

const states = { queued: '대기', running: '계산 중', completed: '완료', failed: '계산 실패', cancelled: '취소됨' }
type Interval = { p10: number, p25: number, p50: number, p75: number, p90: number }
type Result = {
  version: number, seed: number, paths: number, fully_funded_paths: number, correlation_adjusted?: boolean, allocation_basis?: string
  goal: Interval & { month: number, target_krw: number, reached_paths: number }
  distribution: (Interval & { year: number })[]
}
type Listing = { id: string, state: keyof typeof states, submitted_at: string }
type Job = Listing & { result: Result | null, input?: ReturnType<typeof preset>, cached?: boolean, failure_reason?: string | null }
const presetNames = { conservative: '보수 예제', reference: '기준 예제', aggressive: '공격 예제' }
const parameters = {
  conservative: [250, 800, 300, 200],
  reference: [500, 1500, 300, 400],
  aggressive: [650, 2200, 350, 500],
}
const won = (n: number) => n.toLocaleString('ko-KR') + '원'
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
      { label: '주식형', target_weight_bps: 6250, initial_krw: 50_000_000, monthly_saving_krw: 400_000,
        annual_return_bps: stockReturn, annual_volatility_bps: stockRisk },
      { label: '채권형', target_weight_bps: 3750, initial_krw: 30_000_000, monthly_saving_krw: 200_000,
        annual_return_bps: bondReturn, annual_volatility_bps: bondRisk },
    ],
    correlations_bps: [[10_000, 2500], [2500, 10_000]],
    cashflows: [{ label: '예정 지출', starts: 120, ends: 120, amount_krw: -10_000_000 }],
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
const failures: Record<string, string> = { deadline: '계산 시간 제한', cancelled: '요청 취소', validation: '입력 검증 실패', error: '계산 오류', worker_lost: '워커 반복 중단으로 격리됨' }

function ResultView({ job, comparison }: { job: Job, comparison?: Job }) {
  const result = job.result
  if (!result) return <p role="status">{states[job.state]}{job.failure_reason && ' · ' + (failures[job.failure_reason] ?? '처리 오류')}{job.failure_reason === 'deadline' && ' · 같은 입력을 다시 제출해도 실패할 수 있습니다.'}</p>
  return <>
    <p>모델 v{result.version} · 시드 {result.seed} · {result.paths.toLocaleString('ko-KR')}경로 · 현재 구매력 원화</p>
    <p>{result.goal.month}개월 목표 달성 {percentage(result.goal.reached_paths, result.paths)} ({result.goal.reached_paths}/{result.paths})
      {' · '}전체 지출 충당 {percentage(result.fully_funded_paths, result.paths)} ({result.fully_funded_paths}/{result.paths})
      {' · '}목표 시점 중앙값 {won(result.goal.p50)}</p>
    {comparison?.result && <p>비교 작업 · 목표 {comparison.result.goal.month}개월 {won(comparison.result.goal.target_krw)}
      {' · '}달성 {percentage(comparison.result.goal.reached_paths, comparison.result.paths)}
      {' '}({comparison.result.goal.reached_paths}/{comparison.result.paths})
      {' · '}목표 시점 중앙값 {won(comparison.result.goal.p50)}</p>}
    {result.correlation_adjusted && <p role="status">bp 반올림 오차 범위의 상관 행렬을 PSD로 보정하고 충격 분산을 1로 정규화했습니다.</p>}
    <p>표본 오차가 있습니다. 비율의 최대 표준오차는 약 {(50 / Math.sqrt(result.paths)).toFixed(2)}%p입니다.</p>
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
  const notify = useHostedStatus('forecast', input !== savedInput, busy)
  const currentId = job?.id
  const currentState = job?.state

  async function list() {
    if (!foreground.current) return
    const generation = ++listGeneration.current
    try { const next = await api<Listing[]>('/forecasts'); if (generation === listGeneration.current && foreground.current) setJobs(next) }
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
    catch (reason) { setError(reason instanceof SyntaxError ? '전망 입력 JSON을 확인하세요.' : errorMessage(reason)) }
    finally { operationBusy.current = false; setBusy(false) }
  }
  async function submit(adjustment = 0) {
    setSensitivityNotice('')
    await perform(async () => {
      if (adjustment && !job?.input) throw new Error('원본 입력이 있는 작업을 선택하세요.')
      const plan: ReturnType<typeof preset> = adjustment ? structuredClone(job!.input!) : JSON.parse(input)
      if (adjustment) {
        if (!Array.isArray(plan.assets)) throw new SyntaxError()
        let clamped = false
        plan.assets = plan.assets.map(asset => {
          if (asset.annual_volatility_bps <= 0) return asset
          const requested = asset.annual_return_bps + adjustment
          const annual_return_bps = Math.max(-9500, Math.min(10000, requested))
          clamped ||= requested !== annual_return_bps
          return { ...asset, annual_return_bps }
        })
        if (clamped) setSensitivityNotice('민감도 수익률을 상한 10000bp·하한 -9500bp 범위로 조정했습니다.')
      }
      const next = await api<Job>('/forecasts', 'POST', plan)
      if (adjustment && job?.result) setComparison(job)
      setJob({ ...next, input: next.input ?? plan })
      if (!adjustment) setSavedInput(input)
      notify?.('전망 요청을 저장했습니다.'); await list()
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
    if (operationBusy.current || !job || !window.confirm(`전망 ${job.id} · ${job.submitted_at} 작업을 삭제할까요?`)) return
    await perform(async () => {
      await api('/forecasts/' + job.id, 'DELETE')
      if (comparison?.id === job.id) setComparison(undefined)
      setJob(undefined); await list()
    })
  }

  return <main className="shell hosted-shell">
    <h1>다자산 전망</h1>
    {input !== savedInput && <p role="status">전망 · 저장되지 않은 변경이 있습니다.</p>}
    <fieldset className="hosted-book" disabled={busy}>
    <section className="panel hosted-panel">
      <p>가상 수익률과 변동성 예제입니다. 수익률은 산술 기대·명목 기준입니다. 상관·수익률·변동성은 bp(100bp=1%), 금액은 현재 구매력의 원, 현금흐름과 목표 시점은 시작 후 월입니다.</p>
      <div className="row-actions hosted-actions">
        {(Object.keys(presetNames) as (keyof typeof presetNames)[]).map(mode => <button key={mode} className="outlined"
          onClick={() => {
            const next = pretty(preset(mode))
            if (input !== savedInput && next !== input && !window.confirm('미저장 전망 입력을 예제로 교체할까요?')) return
            setInput(next)
          }}>{presetNames[mode]}</button>)}
      </div>
      <p>자산군별 target_weight_bps 합계 10000을 목표 비중으로 사용합니다. 생략하면 초기 잔액 비중으로 연말 리밸런싱합니다. 양수 현금흐름의 allocation_bps를 생략하면 첫 자산군에만 들어가므로 순서에 영향을 받습니다. 음수 지출은 잔액 비중으로 충당합니다.</p>
      <div className="hosted-form">
        <label>자산군·상관·현금흐름 JSON<textarea rows={14} value={input} onChange={event => setInput(event.target.value)} /></label>
      </div>
      <div className="row-actions hosted-actions">
        <button className="primary" disabled={busy} onClick={() => submit()}>전망 실행</button>
        <button className="outlined" disabled={busy || !job?.result || !job.input} onClick={() => submit(-100)}>위험 자산 수익률 −1%p</button>
        <button className="outlined" disabled={busy || !job?.result || !job.input} onClick={() => submit(100)}>위험 자산 수익률 +1%p</button>
      </div>
    </section>
    {error && <p className="error" role="alert">{error}</p>}
    {sensitivityNotice && <p role="status">{sensitivityNotice}</p>}
    <section className="panel hosted-panel">
      <h2>전망 결과</h2>
      {job ? <>
        {pollError && <p role="alert">전망 조회 실패 · {pollError} · 자동으로 다시 조회합니다. 수동 새로고침도 사용할 수 있습니다.</p>}
        <p>작업 {job.id} · 제출 {job.submitted_at ? new Date(job.submitted_at).toLocaleString('ko-KR') : '시각 확인 필요'} · {job.cached ? '캐시 결과 재사용' : '저장 작업'}
          {job.input && ` · ${job.input.assets.length}자산군 · ${job.input.years}년 · ${job.input.paths}경로`}</p>
        {job.input && signature(input) !== signature(job.input) && <p role="status">입력이 바뀌었습니다. 아래 결과는 선택 작업의 이전 입력 기준입니다. 민감도는 선택 작업의 원본 입력으로 계산합니다.</p>}
        {job.state === 'queued' && clock - Date.parse(job.submitted_at) > 60000 && <p role="status">대기가 길어지고 있습니다. 전망 워커의 실행 상태를 확인하세요.</p>}
        <ResultView job={job} comparison={comparison} />
        <div className="row-actions hosted-actions">
          <button onClick={() => select(job.id)}>선택 작업 새로고침</button>
          {(job.state === 'running' || job.state === 'queued') && <button onClick={cancel}>작업 취소</button>}
          <button onClick={remove}>선택한 작업 삭제</button>
        </div>
      </> : <p>전망을 요청하거나 저장된 작업을 선택하세요.</p>}
      <ul className="hosted-records">{jobs.map(row => <li key={row.id}>
        <span>{new Date(row.submitted_at).toLocaleString('ko-KR')} · {states[row.state]}</span>
        <div className="row-actions"><button onClick={() => select(row.id)}>열기</button>
          {row.state === 'completed' && <button onClick={() => select(row.id, true)}>비교로 지정</button>}</div>
      </li>)}</ul>
      <p>지출 충당에 실패한 뒤에도 적립으로 잔액이 회복될 수 있습니다. 전체 지출 충당 비율은 과거 실패를 계속 기억합니다. 은퇴 계산기는 첫 지출 실패 시 해당 경로를 멈춥니다. 결과는 명시한 입력에서 계산한 분포입니다. 운용 수수료와 세금은 포함하지 않습니다.</p>
    </section>
    </fieldset>
  </main>
}
