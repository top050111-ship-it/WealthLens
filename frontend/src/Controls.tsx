import MoneyInput from './MoneyInput'
import { localized, t as tr, localeTag } from './i18n'
import { useEffect, useId, useState } from 'react'
import { ChevronDown, RotateCcw, SlidersHorizontal } from 'lucide-react'
import { example, limits, rateFields, type Field, type Plan } from './model'
import type { Investment } from './portfolio'

const labels: Record<Field, string> = localized({
  age: '현재 나이', retirement: '은퇴 나이', end: '계획 종료 나이', assets: '현재 금융자산',
  saving: '월 저축액', spending: '은퇴 후 월 생활비', pension: '월 연금 수령액',
  pensionAge: '연금 개시 나이', growth: '은퇴 전 수익률 (산술 기대·명목)', retiredGrowth: '은퇴 후 수익률 (산술 기대·명목)', retiredVolatility: '은퇴 후 변동성',
  volatility: '연 변동성', inflation: '물가상승률',
})

function changeField(plan: Plan, key: Field, value: number) {
  const next = { ...plan, [key]: value }
  next.retirement = Math.max(next.age + 1, next.retirement)
  next.end = Math.max(next.retirement + 1, next.end)
  return next
}

type Settings = { plan: Plan, update: (p: Plan) => void }

export function Amount({ plan, update, field, compact = false, fallback }: Settings & {
  field: Field, compact?: boolean, fallback?: number
}) {
  const id = useId()
  const value = plan[field] ?? fallback ?? plan.volatility
  const [min, upper] = limits(plan)[field]
  const max = compact && field === 'retirement' ? Math.min(upper, plan.end - 1) : upper
  const isRate = rateFields.includes(field)
  const isAge = ['age', 'retirement', 'end', 'pensionAge'].includes(field)
  const unit = isAge ? tr("세") : isRate ? '%' : tr("만 원")
  const [draft, setDraft] = useState<string | null>(null)
  const raw = Number(draft)
  const invalid = draft !== null && (!draft.length || !Number.isFinite(raw) ||
    raw < min || raw > max || !(isRate ? /^-?\d+(\.\d?)?$/ : /^\d+$/).test(draft))
  const sliderMax = field === 'assets' ? Math.max(100000, value) :
    !isAge && !isRate ? Math.max(1000, value) : max
  const sliderStep = isAge ? 1 : isRate ? 0.1 : field === 'assets' ? 500 : 10
  const sliderMin = field === 'spending' ? 0 : min
  const percent = (value - sliderMin) / (sliderMax - sliderMin) * 100
  useEffect(() => { setDraft(null) }, [value])
  function commit() {
    setDraft(null)
    if (draft !== null && !invalid && raw !== value) update(changeField(plan, field, raw))
  }
  return (
    <div className={`field ${compact ? 'compact' : ''}`}>
      <div className="field-line">
        <label htmlFor={id}>{labels[field]}</label>
        <div className={`amount ${invalid ? 'invalid' : ''}`}>
          <MoneyInput grouped={!isRate && !isAge} id={id} type="text" inputMode={isRate ? 'decimal' : 'numeric'}
            autoComplete="off" aria-invalid={invalid} aria-describedby={id + '-unit'}
            value={draft ?? String(value)}
            onFocus={event => { setDraft(String(value)); event.currentTarget.select() }}
            onValueChange={raw => setDraft(raw.replace(/,/g, ''))}
            onKeyDown={event => {
              if (event.key === 'Enter') event.currentTarget.blur()
              if (event.key === 'Escape') setDraft(null)
            }}
            onBlur={commit} />
          <span id={id + '-unit'}>{unit}</span>
        </div>
      </div>
      {invalid && <small role="alert">{min}~{max.toLocaleString(localeTag())}{unit}{tr(" 범위를 벗어나면 이전 값으로 돌아갑니다.")}</small>}
      {!compact && <input aria-label={labels[field] + tr(" 조정")} aria-valuetext={value + unit}
        className="slider" type="range" min={sliderMin} max={sliderMax}
        step={sliderStep} value={value}
        style={{ background: `linear-gradient(90deg, var(--blue) ${percent}%, #e5eaf1 ${percent}%)` }}
        onChange={e => update(changeField(plan, field, Math.max(min, Number(e.target.value))))} />}
    </div>
  )
}

export default function Controls({ plan, update, investment, openPortfolio, detach }: Settings & {
  investment?: Investment, openPortfolio: () => void, detach: () => void
}) {
  const input = (field: Field) => <Amount key={field} field={field} plan={plan} update={update} fallback={field === 'retiredVolatility' ? investment?.volatility : undefined} />
  return <div className="panel controls" id="conditions">
    <div className="section-title">
      <h2><SlidersHorizontal size={19} />{tr("설계 조건")}</h2>
      <button className="subtle" onClick={() => { detach(); update({ ...example }) }}><RotateCcw size={15} />{tr("초기화")}</button>
    </div>
    {input('age')}
    {input('retirement')}
    {input('end')}
    <hr />
    {investment ? <div className="linked">
      <b>{tr("내 포트폴리오")}</b>
      <strong>{investment.initialKrw.toLocaleString(localeTag())}{tr("원")}</strong>
      <p>{tr("은퇴 전 연 ")}{investment.growth.toFixed(2)}{tr("% · 변동성 ")}{investment.volatility.toFixed(2)}%</p>
      <div className="split"><button onClick={openPortfolio}>{tr("내역 수정")}</button><button onClick={detach}>{tr("직접 입력으로 전환")}</button></div>
    </div> : <>
      {input('assets')}
      <button className="link-assets" onClick={openPortfolio}>{tr("보유 종목으로 계산하기")}</button>
    </>}
    {input('saving')}
    {input('spending')}
    <details>
      <summary>{tr("연금 ")}<span>{tr("월 ")}{plan.pension.toLocaleString(localeTag())}{tr("만 원")}</span><ChevronDown size={17} /></summary>
      {input('pension')}
      {input('pensionAge')}
      <p>{tr("은퇴와 연금 개시 중 늦은 시점부터 받는 금액입니다. 연금이 없으면 0으로 설정하세요.")}</p>
    </details>
    <details>
      <summary>{tr("수익률과 물가 ")}<ChevronDown size={17} /></summary>
      {!investment && input('growth')}
      {input('retiredGrowth')}
      {!investment && input('volatility')}
      {input('retiredVolatility')}
      {input('inflation')}
      <p>{tr("수익률은 산술 기대·명목 기준입니다. 은퇴 후 변동성 미입력 시 연결 포트폴리오 또는 은퇴 전 값을 사용합니다.")}</p>
    </details>
    <p>{tr("모든 금액은 현재 구매력 기준으로 입력하세요. 매월 저축액과 생활비, 연금은 물가에 따라 바뀝니다.")}</p>
  </div>
}
