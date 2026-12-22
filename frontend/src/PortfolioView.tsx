import MoneyInput, { moneyFormData } from './MoneyInput'
import {currency,language} from './i18n'
import {systemText} from './systemText'
import { localized, localeTag, t as tr } from './i18n'
import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, ChartNoAxesCombined, FileInput, Plus, Wallet, X } from 'lucide-react'
import { importEquityLens, maxSnapshotBytes } from './equityLens'
import HistoricalRiskPreview from './HistoricalRiskPreview'
import { adjust, expectedAccumulation, money, pathCount, type Basis, type Plan } from './model'
import {
  equityExample, growthRange, maxHoldings, maxNameLength, maxSymbolLength, maxValueKrw, normalizedSymbol,
  samplePortfolio, totalKrw, validPortfolio, volatilityRange, type Holding, type Investment,
  type Portfolio, type SavedPortfolio, type SnapshotSource,
} from './portfolio'
import { useForecast } from './useForecast'
import { useHostedStatus } from './hostedState'

const won = (value: number) => (language()==='en'?currency(value):value.toLocaleString(localeTag()) + tr("원"))
const weight = (value: number, total: number) => (100 * value / total).toFixed(1) + '%'
const displayTime = (time: string) => new Date(time).toLocaleString(localeTag(), {
  timeZone: 'Asia/Seoul', dateStyle: 'medium', timeStyle: 'short',
})

function Source({ source }: { source: SnapshotSource }) {
  const weekAgo = Date.now() - 7 * 86400000
  const stale = Date.parse(source.holdingsAt) < weekAgo || (source.observedAt && Date.parse(source.observedAt) < weekAgo)
  return <div className="snapshot">
    <b>EquityLens {source.demo && tr("가상 예시 ")}{source.edited && tr("· 직접 수정됨")}</b>
    <p>{tr("보유 기준 ")}{displayTime(source.holdingsAt)}{tr(" (한국 시간)")}{source.valuedAt && <>{tr(" · 평가 ")}{displayTime(source.valuedAt)}</>}
      {source.observedAt && <>{tr(" · 가장 오래된 시세·환율 ")}{displayTime(source.observedAt)}</>}</p>
    {source.hasWarnings && <p className="caution">{tr("저장본을 재사용했거나 원본에 주의 사항이 있습니다.")}</p>}
    {!source.observedAt && <p className="caution">{tr("일부 시세·환율의 기준 시각을 확인할 수 없습니다.")}</p>}
    {stale && <p className="caution">{tr("7일 이상 지난 자료가 있습니다. 평가액을 확인하세요.")}</p>}
  </div>
}

type Edit = 'new' | 'settings' | Holding

function Rate({ label, name, value, range }: {
  label: string, name: string, value: number, range: readonly [number, number]
}) {
  return <label>{label}{name === 'growth' && tr(" (산술 기대·명목)")} (%)<input aria-label={label + ' (%)'} required name={name} type="number" min={range[0]} max={range[1]}
    step="0.1" defaultValue={value} /></label>
}

function Editor({ edit, portfolio, close, commit, active }: {
  edit: Edit, portfolio: Portfolio, close: () => void, commit: (portfolio: Portfolio) => void
  active: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const [error, setError] = useState('')
  const [dirty, setDirty] = useState(false)
  useHostedStatus('retirement-editor', dirty, false)
  function dismiss() {
    if (!dirty || window.confirm(tr("편집 중인 포트폴리오 입력을 버릴까요?"))) close()
  }
  const row = typeof edit === 'object' ? edit : undefined
  useEffect(() => {
    const dialog = ref.current!
    if (active) dialog.showModal()
    else dialog.close()
    return () => dialog.close()
  }, [active])

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = moneyFormData(event.currentTarget)
    const num = (key: string) => Number(data.get(key))
    let next = { ...portfolio }
    if (edit === 'settings') {
      next = { ...next, cashKrw: num('cash'), cashGrowth: num('cashGrowth'), correlation: num('correlation') }
    } else {
      const symbol = normalizedSymbol(data.get('symbol'))
      if (!symbol) return setError(tr("종목 코드는 영문 또는 숫자로 시작하고 점, 하이픈, 밑줄을 쓸 수 있습니다."))
      if (portfolio.holdings.some(item => item !== row && item.symbol === symbol)) {
        return setError(tr("이미 등록한 종목입니다. 기존 종목의 평가액을 수정하세요."))
      }
      const holding = {
        symbol, name: String(data.get('name')).trim(), valueKrw: num('amount'),
        growth: num('growth'), volatility: num('volatility'),
      }
      next.holdings = row ? next.holdings.map(item => item === row ? holding : item) : [...next.holdings, holding]
      if (next.source && (symbol !== row?.symbol || holding.valueKrw !== row?.valueKrw || holding.name !== row?.name)) {
        next.source = { ...next.source, edited: true }
      }
    }
    if (!validPortfolio(next)) return setError(tr("합계는 1,000억 원까지 가능합니다. 입력 범위와 종목 이름을 확인하세요."))
    commit(next)
  }

  return <dialog ref={ref} className="modal holdings-editor" aria-labelledby="edit-title"
    onCancel={event => { event.preventDefault(); dismiss() }}>
    <div className="section-title">
      <h2 id="edit-title">{edit === 'settings' ? tr("현금과 상관관계") : row ? tr("종목 수정") : tr("종목 추가")}</h2>
      <button className="close" onClick={dismiss} aria-label={tr("닫기")}><X /></button>
    </div>
    {dirty && <p role="status">{tr("저장되지 않은 포트폴리오 입력이 있습니다.")}</p>}
    <form onSubmit={submit} autoComplete="off" onChange={() => setDirty(true)}>
      {edit === 'settings' ? <>
        <label>{tr("보유 현금 (원)")}<MoneyInput name="cash" type="number" inputMode="numeric" required
          defaultValue={portfolio.cashKrw} min={0} max={maxValueKrw} /></label>
        <Rate label={tr("현금 연 수익률")} name="cashGrowth" value={portfolio.cashGrowth} range={growthRange} />
        <Rate label={tr("종목 간 상관계수")} name="correlation" value={portfolio.correlation} range={[0, 100]} />
        <small>{tr("현금 변동성은 0입니다. 상관계수는 모든 종목 쌍에 공통으로 적용합니다. 0%는 무상관, 100%는 같은 방향으로 움직이는 경우입니다.")}</small>
      </> : <>
        <label>{tr("종목 코드")}<input name="symbol" required defaultValue={row?.symbol} maxLength={maxSymbolLength} placeholder={tr("예시 SYNTH-A")} /></label>
        <label>{tr("종목 이름 (선택)")}<input name="name" defaultValue={row?.name} maxLength={maxNameLength} /></label>
        <label>{tr("평가액 (원)")}<MoneyInput name="amount" required type="number" inputMode="numeric" min={1}
          max={maxValueKrw} defaultValue={row?.valueKrw} /></label>
        <Rate label={tr("연 기대수익률")} name="growth" value={row?.growth ?? equityExample.growth} range={growthRange} />
        <Rate label={tr("연 변동성")} name="volatility" value={row?.volatility ?? equityExample.volatility} range={volatilityRange} />
        <small>{tr("원화 기준 연간 가정입니다. 수익률은 −30~30%, 로그수익률 변동성은 0~100%까지 입력할 수 있습니다.")}</small>
      </>}
      {error && <p className="error" role="alert">{systemText(error)}</p>}
      <button className="primary">{tr("변경 적용")}</button>
    </form>
  </dialog>
}

function Importer({ portfolio, commit }: { portfolio: Portfolio, commit: (p: Portfolio) => void }) {
  const fileInput = useRef<HTMLInputElement>(null)
  const [preview, setPreview] = useState<Portfolio>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function select(file: File) {
    setError('')
    setPreview(undefined)
    if (file.size > maxSnapshotBytes) return setError(tr("2MB 이하의 JSON 파일을 선택하세요."))
    setBusy(true)
    try {
      const text = await file.text().catch(() => { throw new Error(tr("파일을 읽을 수 없습니다.")) })
      setPreview(await importEquityLens(text))
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : tr("파일을 확인하세요."))
    } finally { setBusy(false) }
  }
  function replace() {
    if (!preview) return
    const holdings = preview.holdings.map(holding => {
      const old = portfolio.holdings.find(item => item.symbol === holding.symbol)
      return old ? { ...holding, growth: old.growth, volatility: old.volatility } : holding
    })
    const next = { ...portfolio, holdings, source: preview.source }
    if (!validPortfolio(next)) return setError(tr("보유 현금을 포함한 합계가 1,000억 원을 넘습니다."))
    commit(next)
    setError('')
    setPreview(undefined)
  }
  return <div className="importer">
    <input type="file" hidden ref={fileInput} accept=".json,application/json" aria-label={tr("EquityLens 파일")}
      onChange={event => {
        const file = event.target.files?.[0]
        event.currentTarget.value = ''
        if (file) void select(file)
      }} />
    <button className="outlined" disabled={busy} onClick={() => fileInput.current?.click()}>
      <FileInput size={17} />{busy ? tr("파일 확인 중…") : tr("EquityLens JSON 선택")}
    </button>
    <p>{tr("latest_portfolio.json 또는 수기 portfolio.json을 이 기기에서만 읽습니다. 최대 2MB, 100종목까지 지원합니다.")}</p>
    {error && <p className="error" role="alert">{systemText(error)}</p>}
    {preview && <div className="preview">
      <h3>{tr("가져오기 미리보기")}</h3>
      <strong>{preview.holdings.length}{tr("종목 · ")}{won(totalKrw(preview))}</strong>
      {preview.source && <Source source={preview.source} />}
      <div className="preview-list" tabIndex={0}>{preview.holdings.map(item =>
        <div className="split" key={item.symbol}><span>{item.symbol} {item.name}</span><b>{won(item.valueKrw)}</b></div>)}</div>
      <p>{tr("종목 목록 전체를 교체합니다. 현금, 상관계수와 같은 코드의 수익률·변동성은 유지합니다. 새 종목은 예시 가정을 사용합니다.")}</p>
      <div className="row-actions">
        <button className="primary" onClick={replace}>{tr("보유 내역 교체")}</button>
        <button onClick={() => { setPreview(undefined); setError('') }}>{tr("취소")}</button>
      </div>
    </div>}
  </div>
}

const headings = localized(['산술 기대값', '하위 10%', '중앙값', '상위 10%'])

function Outlook({ plan, basis, investment, linked, apply }: {
  plan: Plan, basis: Basis, investment: Investment, linked: boolean, apply: () => void
}) {
  const [includeSaving, setIncludeSaving] = useState(linked)
  const plans = useMemo(() => [includeSaving ? plan : { ...plan, saving: 0 }], [plan, includeSaving])
  const { data, pending } = useForecast(plans, investment)
  const remaining = plan.retirement - plan.age
  const intervals = [...[1, 5, 10].filter(n => n < remaining), remaining]
  return <section className="panel portfolio-panel">
    <h2><ChartNoAxesCombined size={21} />{tr("포트폴리오 예상 가치")}</h2>
    <label className="consent"><input type="checkbox" checked={includeSaving}
      onChange={event => setIncludeSaving(event.target.checked)} />{tr("월 저축 ")}{plan.saving.toLocaleString(localeTag())}{tr("만 원 포함")}</label>
    <p>{plan.age}{tr("세부터 ")}{plan.retirement}{tr("세까지 · 연 물가 ")}{plan.inflation}% · {basis === 'real' ? tr("현재") : tr("미래")}{tr(" 가치")}</p>
    {pending || !data ? <p role="status">{pending ? tr("전망을 계산하고 있습니다…") : tr("계산을 완료할 수 없습니다.")}</p> :
      <div className="table-wrap" tabIndex={0}><table aria-label={tr("포트폴리오 예상 가치")}>
        <thead><tr><th>{tr("시점")}</th>{headings.map(label => <th key={label}>{label}</th>)}</tr></thead>
        <tbody>{intervals.map(years => {
          const point = data[0].points[years]
          const expected = expectedAccumulation(plans[0], investment, years)
          const factor = adjust(plan, basis, point.age)
          return <tr key={years} className={years === remaining ? 'highlight' : ''}>
            <th>{years === remaining ? tr("은퇴 · {0}세", point.age) : tr("{0}년 후", years)}</th>
            {[expected, point.p10, point.median, point.p90].map((amount, i) =>
              <td key={i} data-label={headings[i]}>{money(amount * factor)}{tr(" 원")}</td>)}
          </tr>
        })}</tbody>
      </table></div>}
    <p>{tr("산술 기대값은 가정한 수익률로 계산한 이론상 평균입니다. 몬테카를로 ")}{pathCount.toLocaleString(localeTag())}{tr("개 경로의 중간 80%가 하위 10%와 상위 10% 사이에 있습니다. 실제 수익을 보장하지 않습니다.")}</p>
    <hr />
    <p>{linked ? tr("내역 변경은 은퇴 설계와 시나리오 비교에 바로 반영됩니다.") : tr("연결하면 종목과 현금 합계가 직접 입력한 금융자산을 대체합니다.")}{tr(" 은퇴 설계에서는 월 저축을 항상 포함하며, 은퇴 후 연 수익률은 ")}{plan.retiredGrowth}{tr("%로 설정되어 있습니다.")}</p>
    <button className="primary" onClick={apply}>{linked ? tr("은퇴 설계 보기") : tr("은퇴 설계에 반영")}<ArrowRight size={17} /></button>
  </section>
}

export default function PortfolioView({ saved, change, investment, plan, basis, apply, active = true }: {
  saved: SavedPortfolio, change: (value: SavedPortfolio) => void, investment?: Investment,
  plan: Plan, basis: Basis, apply: () => void
  active?: boolean
}) {
  const [edit, setEdit] = useState<Edit>()
  const { portfolio, linked } = saved
  const { holdings, source, cashKrw } = portfolio
  function commit(next: Portfolio) {
    change({ portfolio: next, linked: linked && totalKrw(next) > 0 })
    setEdit(undefined)
  }
  function remove(holding: Holding) {
    const remaining = holdings.filter(item => item !== holding)
    commit({ ...portfolio, holdings: remaining, source: source && remaining.length ? { ...source, edited: true } : null })
  }
  return <div className="portfolio">
    <section className="panel portfolio-panel inventory">
      <div className="section-title">
        <h2><Wallet size={20} />{tr("보유 자산")}</h2>
        <button className="primary" disabled={holdings.length >= maxHoldings}
          onClick={() => setEdit('new')}><Plus size={17} />{tr("종목 추가")}</button>
      </div>
      <Importer portfolio={portfolio} commit={commit} />
      {source && <Source source={source} />}
      {holdings.length === 0 && !investment &&
        <button className="link-assets" onClick={() => commit(samplePortfolio)}>{tr("예시 포트폴리오 불러오기")}</button>}
      <div className="holdings-list">
        {holdings.map(row => <div className="holding" key={row.symbol}>
          <div className="split"><b>{row.symbol} {row.name}</b><strong>{won(row.valueKrw)}</strong></div>
          <div className="split">
            <span>{tr("비중 ")}{weight(row.valueKrw, investment!.initialKrw)}{tr(" · 연 ")}{row.growth}{tr("% · 변동성 ")}{row.volatility}%</span>
            <div className="row-actions">
              <button aria-label={row.symbol + tr(" 수정")} onClick={() => setEdit(row)}>{tr("수정")}</button>
              <button aria-label={row.symbol + tr(" 삭제")} onClick={() => remove(row)}>{tr("삭제")}</button>
            </div>
          </div>
        </div>)}
      </div>
      <div className="holding">
        <div className="split"><b>{tr("현금 ")}{investment && weight(cashKrw, investment.initialKrw)}</b><strong>{won(cashKrw)}</strong></div>
        <div className="split">
          <span>{tr("연 ")}{portfolio.cashGrowth}{tr("% · 종목 간 상관 ")}{portfolio.correlation}%</span>
          <button onClick={() => setEdit('settings')}>{tr("현금·상관 수정")}</button>
        </div>
      </div>
      <p>{tr("새 종목의 연 수익률 ")}{equityExample.growth}{tr("%와 변동성 ")}{equityExample.volatility}{tr("%는 예시입니다. 원화 기준 가정을 직접 검토하세요. 현금은 별도로 입력합니다.")}</p>
    </section>
    <div className="results">
      {investment ? <>
        <section className="panel portfolio-panel allocation">
          <h3>{tr("현재 평가액 합계 ")}{linked && <span className="demo">{tr("은퇴 설계 연결됨")}</span>}</h3>
          <strong>{won(investment.initialKrw)}</strong>
          <div className="meter" aria-hidden="true">
            <div style={{ width: weight(investment.initialKrw - cashKrw, investment.initialKrw) }} />
          </div>
          <div className="split"><span>{tr("종목 ")}{weight(investment.initialKrw - cashKrw, investment.initialKrw)}</span>
            <span>{tr("현금 ")}{weight(cashKrw, investment.initialKrw)}</span></div>
          <div className="risk">
            <div>{tr("연 기대수익률")}<b>{investment.growth.toFixed(2)}%</b></div>
            <div>{tr("연 변동성")}<b>{investment.volatility.toFixed(2)}%</b></div>
          </div>
        </section>
        <Outlook plan={plan} basis={basis} investment={investment} linked={linked} apply={apply} />
      </> : <section className="panel portfolio-panel empty">
        <ChartNoAxesCombined size={36} />
        <h2>{tr("지금 가진 자산은 은퇴할 때 얼마가 될까요?")}</h2>
        <p>{tr("종목별 평가액을 입력하거나 EquityLens에서 가져오세요. 보유 비중을 바탕으로 은퇴 시점까지의 기대값과 예상 범위를 계산합니다.")}</p>
      </section>}
    </div>
    {holdings.length > 0 && <HistoricalRiskPreview portfolio={portfolio} />}
    {edit && <Editor active={active} edit={edit} portfolio={portfolio} close={() => setEdit(undefined)} commit={commit} />}
  </div>
}
