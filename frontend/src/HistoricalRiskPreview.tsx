import { useMemo, useRef, useState } from 'react'
import { FileInput, History } from 'lucide-react'
import { historicalRisk, maxHistoryBytes, minRiskMonths, monthLabel, pairRisk, readHistory } from './historicalRisk'
import HistoricalReplay from './HistoricalReplay'
import type { Portfolio } from './portfolio'

const months = (start: number, end: number) => `${monthLabel(start)} ~ ${monthLabel(end)}`
const won = (value: number) => value.toLocaleString('ko-KR') + '원'
const assumedVolatility = '현재 연 변동성'
const historicalVolatility = '과거 연환산 변동성'
const assumedCorrelation = '현재 공통 가정'
const historicalCorrelation = '과거 쌍별 상관'

function coverage(covered: number, total: number) {
  if (!total) return '평가액 없음'
  const percent = 100 * covered / total
  if (covered > 0 && percent < .01) return '0.01% 미만'
  if (covered < total && percent > 99.99) return '99.99% 초과'
  return percent.toFixed(2) + '%'
}

function RiskResults({ history, portfolio }: { history: ReturnType<typeof readHistory>, portfolio: Portfolio }) {
  const { holdings, coveredKrw, totalKrw, unmatched } = useMemo(() => historicalRisk(history, portfolio), [history, portfolio])
  const [selected, setSelected] = useState('')
  const candidates = holdings.filter(row => row.series)
  const reference = candidates.find(row => row.holding.symbol === selected) ??
    candidates.find(row => row.volatility !== null) ?? candidates[0]
  const count = holdings.filter(row => row.volatility !== null).length
  const unmatchedIssues = unmatched.flatMap(([symbol, entry]) => 'reason' in entry ? [`${symbol} · ${entry.reason}`] : [])

  return <>
    <div className="history-coverage" role="status">
      <strong>변동성 커버리지 {coverage(coveredKrw, totalKrw)}</strong>
      <p>{count}/{holdings.length}종목 · 표시 대상 평가액 {won(coveredKrw)} / 현금 포함 전체 {won(totalKrw)}</p>
      <p>{history.kind === 'synthetic' ? '합성 예제 · ' : ''}파일 기준일 {history.asOf} (UTC) · 기준 통화 KRW</p>
      <p>기기 날짜 기준 최근 완료월 {monthLabel(history.lastCompleted)} (UTC)</p>
    </div>
    {unmatched.length > 0 && <p>현재 보유 목록과 일치하지 않는 이력 {unmatched.length}개가 있습니다.</p>}
    {unmatchedIssues.length > 0 && <ul className="history-issues">{unmatchedIssues.map(issue => <li key={issue}>{issue}</li>)}</ul>}
    <h3>종목별 변동성</h3>
    <div className="table-wrap" tabIndex={0}><table aria-label="종목별 과거 변동성">
      <thead><tr><th scope="col">종목</th><th scope="col">{assumedVolatility}</th>
        <th scope="col">{historicalVolatility}</th><th scope="col">관측 기간·출처</th></tr></thead>
      <tbody>{holdings.map(({ holding, series, volatility, reason }) => <tr key={holding.symbol}>
        <th scope="row">{holding.symbol}</th>
        <td data-label={assumedVolatility}>{holding.volatility}%</td>
        <td data-label={historicalVolatility}>{volatility === null ? <small>{reason}</small> : <strong>{(100 * volatility).toFixed(2)}%</strong>}</td>
        <td data-label="관측 기간·출처">
          {series ? <div className="history-source">
            <b>{months(series.start, series.end)} · {series.logs.length}개월</b>
            {series.end < history.lastCompleted && <small className="history-caution">최근 완료월 미포함</small>}
            <small>{series.source.name} · {series.source.reference}</small>
            {series.fx.mode === 'none' ? <small>원화 원자료</small> : <small>
              {series.fx.mode === 'converted' ? '출처에서 원화 환산' : '월말 USD/KRW 환산'} · {series.fx.source.name} · {series.fx.source.reference}
            </small>}
          </div> : '—'}
        </td>
      </tr>)}</tbody>
    </table></div>
    <h3>종목 쌍별 상관관계</h3>
    {reference && holdings.length > 1 ? <>
      <label className="history-reference">비교 기준 종목
        <select value={reference.holding.symbol} onChange={event => setSelected(event.target.value)}>
          {candidates.map(row => <option key={row.holding.symbol}>{row.holding.symbol}</option>)}
        </select>
      </label>
      <div className="table-wrap" tabIndex={0}><table aria-label="종목 쌍별 과거 상관관계">
        <thead><tr><th scope="col">비교 종목</th><th scope="col">{assumedCorrelation}</th>
          <th scope="col">{historicalCorrelation}</th><th scope="col">공통 관측 기간</th></tr></thead>
        <tbody>{holdings.filter(row => row !== reference).map(row => {
          const { correlation, period, reason } = pairRisk(reference.series, row.series)
          return <tr key={row.holding.symbol}>
            <th scope="row">{row.holding.symbol}</th>
            <td data-label={assumedCorrelation}>{(portfolio.correlation / 100).toFixed(3)}</td>
            <td data-label={historicalCorrelation}>{correlation === null ? <small>{reason}</small> : <strong>{correlation.toFixed(3)}</strong>}</td>
            <td data-label="공통 관측 기간">{period?.count ? `${months(period.start, period.end)} · ${period.count}개월` : period ? '0개월' : '—'}</td>
          </tr>
        })}</tbody>
      </table></div>
    </> : <p>상관관계를 확인하려면 보유 종목 두 개의 월별 이력이 필요합니다.</p>}
    <HistoricalReplay history={history} portfolio={portfolio} />
  </>
}

function HistoryPicker({ portfolio }: { portfolio: Portfolio }) {
  const input = useRef<HTMLInputElement>(null)
  const [history, setHistory] = useState<ReturnType<typeof readHistory>>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function select(file: File) {
    setError('')
    setHistory(undefined)
    if (file.size > maxHistoryBytes) return setError('2MB 이하의 월별 총수익률 JSON 파일을 선택하세요.')
    setBusy(true)
    try {
      const text = await file.arrayBuffer().then(bytes => new TextDecoder('utf-8', { fatal: true }).decode(bytes))
        .catch(() => { throw new Error('파일을 읽을 수 없습니다. UTF-8 JSON 파일을 확인하세요.') })
      setHistory(readHistory(text))
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '월별 총수익률 파일을 확인하세요.')
    } finally { setBusy(false) }
  }

  return <>
    <p>배당·분할을 반영한 월별 총수익률 JSON(v1)을 이 기기에서 읽습니다. {minRiskMonths}개월부터 과거 위험을 표시합니다. 과거 수치는 미래 위험을 보장하지 않습니다.</p>
    <input ref={input} type="file" hidden accept=".json,application/json" aria-label="월별 총수익률 파일"
      onChange={event => {
        const file = event.currentTarget.files?.[0]
        event.currentTarget.value = ''
        if (file) void select(file)
      }} />
    <button className="outlined history-file" disabled={busy} onClick={() => input.current?.click()}>
      <FileInput size={17} />{busy ? '파일 확인 중…' : '월별 총수익률 JSON 선택'}
    </button>
    {error && <p role="alert" className="error">{error}</p>}
    {history && <RiskResults history={history} portfolio={portfolio} />}
  </>
}

export default function HistoricalRiskPreview({ portfolio }: { portfolio: Portfolio }) {
  const [open, setOpen] = useState(false)
  return <section className="panel portfolio-panel history-panel" aria-labelledby="history-title">
    <div className="section-title">
      <h2 id="history-title"><History size={20} />과거 위험 미리보기</h2>
      <button className="outlined" aria-expanded={open} aria-controls="history-preview" onClick={() => setOpen(!open)}>
        {open ? '미리보기 닫기' : '미리보기 열기'}
      </button>
    </div>
    <p>현재 가정과 과거 원화 변동성·상관관계를 비교합니다. 이 화면은 읽기 전용입니다.</p>
    <div id="history-preview">{open && <HistoryPicker portfolio={portfolio} />}</div>
  </section>
}
