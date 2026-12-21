import {currency,language} from './i18n'
import { localeTag, t as tr } from './i18n'
import { useState } from 'react'
import { monthLabel, replayHistory, replayWindow, type readHistory } from './historicalRisk'
import type { Portfolio } from './portfolio'

const won = (value: number) => (language()==='en'?currency(Math.round(value)):Math.round(value).toLocaleString(localeTag()) + tr("원"))
const percent = (ratio: number) => (ratio * 100).toFixed(2) + '%'

export default function HistoricalReplay({ history, portfolio }: { history: ReturnType<typeof readHistory>, portfolio: Portfolio }) {
  const window = replayWindow(history, portfolio)
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  if (!window) return <>
    <h3>{tr("과거 구간 재현")}</h3>
    <p>{tr("보유 종목 모두에 정렬된 공통 월별 이력이 필요합니다.")}</p>
  </>
  const first = monthLabel(window.start)
  const last = monthLabel(window.end)
  const replayStart = from || first
  const replayEnd = to || last
  const result = replayHistory(history, portfolio, replayStart, replayEnd)

  return <>
    <hr />
    <h3>{tr("과거 구간 재현 · 보유 종목")}</h3>
    <p>{tr("현재 종목별 평가액을 선택한 과거 구간의 시작 금액으로 둡니다. 현금 ")}{won(portfolio.cashKrw)}{tr("은 재현 범위 밖이며, 매월 보유를 유지한 원화 경로를 보여줍니다.")}</p>
    <div className="hosted-settings">
      <label>{tr("재현 시작 월")}<input type="month" min={first} max={last} value={replayStart} onChange={e => setFrom(e.target.value)} /></label>
      <label>{tr("재현 종료 월")}<input type="month" min={first} max={last} value={replayEnd} onChange={e => setTo(e.target.value)} /></label>
    </div>
    {result ? <>
      <p>{tr("시작 ")}{won(result.initialKrw)}{tr(" · 누적 총수익률 ")}{percent(result.totalReturn)}{tr(" · 월말 기준 최대 낙폭 ")}{percent(result.maxDrawdown)}</p>
      <div className="table-wrap" tabIndex={0}><table aria-label={tr("과거 종목 평가액 경로")}>
        <thead><tr><th scope="col">{tr("관측 월")}</th><th scope="col">{tr("종목 평가액")}</th></tr></thead>
        <tbody>{result.points.map(({ month, valueKrw }) => <tr key={month}>
          <th scope="row">{month}</th><td data-label={tr("종목 평가액")}>{won(valueKrw)}</td>
        </tr>)}</tbody>
      </table></div>
    </> : <p role="status">{tr("재현할 기간과 각 종목의 관측값을 확인하세요. 사용 가능 기간은 ")}{first} ~ {last}{tr("입니다.")}</p>}
  </>
}
