import InputGuide from './InputGuide'
import { localized, t as tr, localeTag } from './i18n'
import { useHostedStatus } from './hostedState'
import { useEffect, useMemo, useState } from 'react'
import {
  ArrowLeftRight, BookOpen, Bookmark, ChartNoAxesCombined, ChartSpline, Check,
  ChevronDown, CircleHelp, Coins, Info, LockKeyhole, ShieldCheck, SlidersHorizontal,
  UserRound, Wallet,
} from 'lucide-react'
import { Account } from './Account'
import Chart from './Chart'
import Controls, { Amount } from './Controls'
import { adjust, example, modelVersion, money, pathCount, percent, seed, type Basis, type Forecast, type Plan } from './model'
import { investmentFor, emptyPortfolio, type Investment, type SavedPortfolio } from './portfolio'
import PortfolioView from './PortfolioView'
import { useForecast } from './useForecast'

const tabs = localized({
  design: { label: '은퇴 설계', icon: ChartSpline },
  portfolio: { label: '내 포트폴리오', icon: Wallet },
  compare: { label: '시나리오 비교', icon: ArrowLeftRight },
  method: { label: '계산 기준', icon: BookOpen },
})
type Tab = keyof typeof tabs

function Summary({ result, plan, basis }: { result: Forecast, plan: Plan, basis: Basis }) {
  const conversion = adjust(plan, basis, plan.retirement)
  const median = result.points[plan.retirement - plan.age].median * conversion
  return <div className="summary">
    <article className="panel metric">
      <h3><span className="symbol"><Wallet /></span>{tr("은퇴 시 예상 자산")}</h3>
      <strong>{money(median)}<small>{tr(" 원")}</small></strong>
      <p>{plan.retirement}{tr("세 시점 중앙값")}</p>
    </article>
    <article className="panel metric success">
      <h3><span className="symbol"><ShieldCheck /></span>{tr("생활비 충당 확률")}</h3>
      <strong>{percent(result.successes)}</strong>
      <p>{result.successes}/{pathCount}{tr("경로 · ")}{plan.end}{tr("세까지 생활비를 충당한 비율")}</p>
    </article>
    <article className="panel metric budget">
      <h3><span className="symbol"><Coins /></span>{tr("월 지출 가능액")}</h3>
      <strong>{money(result.budget * conversion)}<small>{tr(" 원")}</small></strong>
      <p>{tr("충당 확률 90% 기준")}{basis === 'nominal' ? tr(" · 은퇴 시점") : ''}</p>
    </article>
  </div>
}

function Reading({ result, plan }: { result: Forecast, plan: Plan }) {
  const { successes, depletionAge } = result
  return <section className="panel reading">
    <h2><ChartNoAxesCombined />{tr("은퇴 생활비 점검")}</h2>
    <p>{tr("매월 현재 가치로 ")}<b>{plan.spending.toLocaleString(localeTag())}{tr("만 원")}</b>{tr("을 쓰면")}{' '}{pathCount.toLocaleString()}{tr("개 경로 중 ")}<b>{successes.toLocaleString()}{tr("개")}</b>{tr("에서 ")}{plan.end}{tr("세까지 생활비를 충당합니다.")}{depletionAge !== null && <>{tr(" 부족한 경로에서 처음 생활비가 모자란 나이의 중앙값은 ")}<b>{depletionAge.toFixed(1)}{tr("세")}</b>{tr("입니다.")}</>}
    </p>
    <div className="meter" aria-hidden="true"><div style={{ width: percent(successes) }} /></div>
    <div className="split"><span>{tr("충당 ")}{percent(successes)}</span><span>{tr("부족 ")}{percent(pathCount - successes)}</span></div>
  </section>
}

function Compare({ plan, basis, investment, apply }: {
  plan: Plan, basis: Basis, investment?: Investment, apply: (p: Plan) => void
}) {
  const [first, setFirst] = useState({ ...plan, retirement: Math.max(plan.age + 1, plan.retirement - 5) })
  const [second, setSecond] = useState({ ...plan, retirement: Math.min(plan.end - 1, 85, plan.retirement + 5) })
  const plans = useMemo(() => [plan, first, second], [plan, first, second])
  const { data, pending } = useForecast(plans, investment)

  return <section className="comparison">
    <p>{investment && tr("내 포트폴리오를 세 계획에 모두 반영했습니다. ")}{tr("같은 시장 경로에서 은퇴 나이와 월 생활비를 바꿔 보세요. 비교 중인 조건은 ‘설계에 적용’을 눌러야 내 계획에 반영됩니다.")}</p>
    <div className="comparison-cards">
      {plans.map((p, i) => {
        const r = data?.[i]
        const factor = adjust(p, basis, p.retirement)
        const update = i === 1 ? setFirst : setSecond
        return <article className="panel compare-card" key={i}>
          <h2>{[tr("현재 계획"), tr("시나리오 A"), tr("시나리오 B")][i]}</h2>
          {i === 0 ? <>
            <div className="field-line">{tr("은퇴 나이 ")}<b>{plan.retirement}{tr("세")}</b></div>
            <div className="field-line">{tr("은퇴 후 월 생활비 ")}<b>{plan.spending.toLocaleString()}{tr("만 원")}</b></div>
          </> : <>
            <Amount compact field="retirement" plan={p} update={update} />
            <Amount compact field="spending" plan={p} update={update} />
          </>}
          <hr />
          {r && !pending ? <>
            <p>{tr("예상 은퇴 자산 · 중앙값")}</p><strong>{money(r.points[p.retirement - p.age].median * factor)}{tr(" 원")}</strong>
            <p>{tr("생활비 충당 확률")}</p><strong>{percent(r.successes)}</strong>
            <p>{tr("월 지출 가능액 · 90% 기준")}</p><strong>{money(r.budget * factor)}{tr(" 원")}</strong>
          </> : <p role="status">{pending ? tr("계산 중…") : tr("계산을 완료할 수 없습니다.")}</p>}
          {i > 0 && <button className="outlined" onClick={() => apply(p)} disabled={!r || pending}>{tr("설계에 적용")}</button>}
        </article>
      })}
    </div>
  </section>
}

function Method() {
  return <section className="panel method">
    <h2>{tr("결과 읽는 법")}</h2>
    <p><b>{tr("은퇴 시 예상 자산")}</b>{tr("은 은퇴 직전 마지막 저축을 마친 시점의 중앙값입니다. 그래프의 진한 영역은 각 나이의 25~75백분위, 연한 영역까지 합치면 10~90백분위입니다. 같은 선 위의 값도 시점마다 서로 다른 경로에서 나올 수 있습니다.")}</p>
    <p><b>{tr("생활비 충당 확률")}</b>{tr("은 은퇴 직후부터 계획 종료 나이까지 매월 전액을 지출할 수 있었던 경로의 비율입니다. 한 번이라도 부족하면 해당 경로의 이후 자산은 0으로 표시합니다. 마지막 잔액이 정확히 0이어도 전액 지급했으면 성공입니다.")}</p>
    <p><b>{tr("월 지출 가능액")}</b>{tr("은 각 경로에서 모든 월말 잔액을 0 이상으로 유지하는 최대 생활비를 구한 뒤, 최소 90%의 경로가 충당하는 금액을 만 원 단위로 내림한 값입니다. 90%는 비교용 기준입니다.")}</p>
    <h2>{tr("계산 가정")}</h2>
    <p>{tr("단일 포트폴리오에서 연 명목 기대수익률, 연 로그수익률 변동성, 물가상승률을 월 단위로 환산합니다. 매월 독립적인 정규 난수로 로그정규 수익을 발생시킵니다. 수익률은 산술 기대·명목 기준이며 은퇴 전후 기대수익률과 변동성을 별도로 설정합니다. 은퇴 후 변동성 미지정 시 연결 포트폴리오 또는 은퇴 전 값을 기본으로 사용합니다.")}</p>
    <p><b>{tr("내 포트폴리오")}</b>{tr("를 연결하면 종목과 현금 합계를 초기 자산으로 사용합니다. 은퇴 전 수익률은 비중 가중평균입니다. 종목 간 상관과 각 종목의 변동성으로 전체 변동성을 근사해 은퇴 전과 은퇴 후 기본값에 적용합니다. 현금 변동성은 0으로 봅니다. 은퇴 후 수익률은 설계 조건을 따릅니다.")}</p>
    <p>{tr("현재 비중을 유지한다고 가정해 전체 자산을 한 번에 시뮬레이션합니다. 산술 기대값은 매월 기대 성장률을 적용한 이론상 평균이며, 큰 상승이 드물게 발생하면 중앙값보다 높을 수 있습니다. 종목별 수익률과 변동성은 사용자가 설정하는 원화 기준 가정입니다. 시세와 환율은 자동 갱신되지 않습니다.")}</p>
    <p>{tr("월초 잔액에 실질 수익을 반영하고 월말에 저축하거나, 은퇴 후에는 연금을 더하고 생활비를 뺍니다. 연금은 은퇴 나이와 연금 개시 나이 중 늦은 시점부터 반영합니다. 저축·생활비·연금의 현재 구매력은 일정하다고 봅니다.")}</p>
    <p>{tr("현재 가치는 오늘의 구매력입니다. 미래 가치는 해당 나이까지 물가가 오른 금액으로, 월 지출 가능액은 은퇴 첫 시점 기준입니다. 모든 입력은 현재 가치입니다.")}</p>
    <p>{tr("초기값은 가상의 예시입니다. 세금, 수수료, 의료비 급증, 부채 상환, 주택 매각과 시장 충격의 연속성은 반영하지 않습니다. 계산 결과는 시뮬레이션 추정치이며 실제 은퇴 생활을 보장하지 않습니다.")}</p>
    <small>{tr("모델 v")}{modelVersion} · {pathCount.toLocaleString()}{tr("개 경로 · 고정 시드 ")}{seed}{tr(" · 표본 오차가 있습니다 (비율 최대 표준오차 약 ")}{(50 / Math.sqrt(pathCount)).toFixed(2)}{tr("%p). 금액과 단위 경계는 표시 자리에서 반올림합니다.")}</small>
  </section>
}

function Dashboard({ plan, update, basis, showMethod, investment, openPortfolio, detach }: {
  plan: Plan, update: (p: Plan) => void, basis: Basis, showMethod: () => void
  investment?: Investment, openPortfolio: () => void, detach: () => void
}) {
  const plans = useMemo(() => [plan], [plan])
  const { data, computed, pending } = useForecast(plans, investment)
  const [editing, setEditing] = useState(false)
  return <div className="layout">
    <div className={`sidebar ${editing ? 'expanded' : ''}`}>
      <button className="mobile-controls" aria-expanded={editing} aria-controls="conditions" onClick={() => setEditing(!editing)}>
        <SlidersHorizontal size={18} />{tr("설계 조건 ")}<span>{plan.retirement}{tr("세 은퇴 · 월 ")}{plan.spending.toLocaleString()}{tr("만 원")}</span>
        <ChevronDown size={17} />
      </button>
      <Controls plan={plan} update={update} investment={investment} openPortfolio={openPortfolio} detach={detach} />
      {editing && <button className="mobile-apply primary" onClick={() => { setEditing(false); window.scrollTo(0, 0) }}>{tr("결과 보기")}</button>}
    </div>
    <div className="results" aria-busy={pending}>
      {data && computed ? <>
        {pending && <div className="recalculating" role="status">{tr("다시 계산 중…")}</div>}
        <Summary result={data[0]} plan={computed[0]} basis={basis} />
        <Chart result={data[0]} plan={computed[0]} basis={basis} />
        <Reading result={data[0]} plan={computed[0]} />
      </> : <div className="panel status" role="status">
        {pending ? tr("자산 전망을 계산하고 있습니다…") : <>{tr("계산을 완료하지 못했습니다.")}<button className="outlined" onClick={() => update({ ...plan })}>{tr("다시 계산")}</button>
        </>}
      </div>}
      <div className="footnote"><Info size={16} />{tr(" 시뮬레이션 추정치로, 실제 결과와 다를 수 있습니다.")}<button onClick={showMethod}>{tr("계산 기준 보기")}</button>
      </div>
    </div>
  </div>
}

export default function App({ hosted = false, active = true }: { hosted?: boolean, active?: boolean }) {
  const [tab, setTab] = useState<Tab>('design')
  const [saved, setSaved] = useState<SavedPortfolio>({ portfolio: emptyPortfolio, linked: false })
  const portfolioInvestment = useMemo(() => investmentFor(saved.portfolio), [saved.portfolio])
  const investment = saved.linked ? portfolioInvestment : undefined
  function changePortfolio(value: SavedPortfolio) {
    setLoaded(false)
    setSaved(value)
  }
  const [plan, setPlan] = useState(example)
  const [basis, setBasis] = useState<Basis>('real')
  const [modal, setModal] = useState<'save' | 'account' | null>(null)
  const [loaded, setLoaded] = useState(false)
  const signature = JSON.stringify({ plan, saved })
  const [baseline, setBaseline] = useState(signature)
  const [accountBusy, setAccountBusy] = useState(false)
  const dirty = signature !== baseline
  const notify = useHostedStatus('retirement', hosted && dirty, accountBusy)
  const isExample = !investment && JSON.stringify(plan) === JSON.stringify(example)
  function navigate(index: Tab) {
    setTab(index)
    window.scrollTo(0, 0)
  }
  useEffect(() => {
    const reset = (event: PageTransitionEvent) => { if (event.persisted) location.reload() }
    window.addEventListener('pageshow', reset)
    return () => window.removeEventListener('pageshow', reset)
  }, [])
  function update(p: Plan) { setLoaded(false); setPlan(p) }
  return <>
    <header>
      <div className="shell header-inner">
        <button className="brand" onClick={() => navigate('design')} aria-label={tr("WealthLens 홈")}>
          <span className="logo"><ChartNoAxesCombined size={24} strokeWidth={2.5} /></span>WealthLens
        </button>
        <nav aria-label={tr("주 메뉴")}>
          {(Object.keys(tabs) as Tab[]).map(key => {
            const { label, icon: Icon } = tabs[key]
            return <button key={key} aria-current={tab === key ? 'page' : undefined} onClick={() => navigate(key)}>
              <Icon size={18} />{label}
            </button>
          })}
        </nav>
        <div className="actions">
          {!hosted && <a href="/demo" target="_blank" rel="noreferrer noopener">{tr("합성 데모")}</a>}
          <button onClick={() => setModal('account')} className="account" aria-label={tr("내 계정")}><UserRound size={19} /><span>{tr("내 계정")}</span></button>
          {(tab === 'design' || tab === 'portfolio') && <button className="primary" onClick={() => setModal('save')}><Bookmark size={17} />{tr("계획 저장")}</button>}
        </div>
      </div>
    </header>
    {hosted && dirty && <p className="shell" role="status">{tr("은퇴 계산기 · 저장되지 않은 변경이 있습니다.")}</p>}
    <main className="shell">
      <div className="page-top">
        <div>
          <div className="title-row"><h1>{tabs[tab].label}</h1>
            {(tab === 'design' || tab === 'compare') && isExample && !loaded && <span className="demo">{tr("예시 데이터")}</span>}
            {investment && tab === 'design' && <button className="demo" onClick={() => navigate('portfolio')}>{tr("포트폴리오 연결됨")}</button>}
            {loaded && tab === 'design' && <span className="demo"><Check size={14} />{tr("불러옴")}</span>}
          </div>
          {tab === 'design' && <p>{tr("은퇴 시점의 자산과 매월 감당할 수 있는 생활비를 살펴보세요.")}</p>}
        </div>
        {tab !== 'method' && <div className="basis">
          <button className="help" aria-label={tr("가치 기준 설명")} onClick={() => navigate('method')}><CircleHelp size={17} /></button>
          <div className="segmented">
            <button aria-pressed={basis === 'real'} onClick={() => setBasis('real')}>{tr("현재 가치")}</button>
            <button aria-pressed={basis === 'nominal'} onClick={() => setBasis('nominal')}>{tr("미래 가치")}</button>
          </div>
        </div>}
      </div>
      <InputGuide topic={tab === 'design' ? 'retirement' : tab} />
      {tab === 'design' && <Dashboard plan={plan} update={update} basis={basis} showMethod={() => navigate('method')}
        investment={investment} openPortfolio={() => navigate('portfolio')}
        detach={() => changePortfolio({ ...saved, linked: false })} />}
      {tab === 'portfolio' && <PortfolioView active={active} plan={plan} basis={basis} saved={saved}
        investment={portfolioInvestment} change={changePortfolio}
        apply={() => { changePortfolio({ ...saved, linked: true }); navigate('design') }} />}
      {tab === 'compare' && <Compare plan={plan} basis={basis} investment={investment}
        apply={p => { update(p); navigate('design') }} />}
      {tab === 'method' && <Method />}
    </main>
    <footer className="shell"><LockKeyhole size={15} />{tr("직접 저장할 때만 암호화된 계획을 전송합니다.")}</footer>
    {modal && <Account hosted={hosted} active={active} intent={modal} plan={plan} savedPortfolio={saved} onClose={() => setModal(null)}
      busyChanged={setAccountBusy} onSaved={() => { setBaseline(signature); notify?.(tr("은퇴 계획을 암호화해 저장했습니다.")) }} onDeleted={() => setBaseline('')}
      confirmReplace={hosted ? () => !dirty || window.confirm(tr("저장되지 않은 은퇴 계획과 포트폴리오를 교체할까요?")) : undefined}
      onLoad={(p, holdings, persisted) => { setPlan(p); setSaved(holdings); if (persisted) setBaseline(JSON.stringify({ plan: p, saved: holdings })); setLoaded(true); setModal(null); navigate('design') }} />}
  </>
}
