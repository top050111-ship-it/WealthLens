import { localized, t as tr, localeTag } from './i18n'
import { useEffect, useRef, useState } from 'react'
import { ChartNoAxesCombined, Table2 } from 'lucide-react'
import { adjust, money, type Basis, type Forecast, type Plan, type Point } from './model'

type Props = { plan: Plan, result: Forecast, basis: Basis }
type Band = Exclude<keyof Point, 'age'>
const bands: [Band, string][] = localized([
  ['p90', '상위 10%'], ['p75', '상위 25%'], ['median', '중앙값'],
  ['p25', '하위 25%'], ['p10', '하위 10%'],
])

function chartScale(maximum: number) {
  const ideal = Math.max(1, maximum / 4)
  const magnitude = 10 ** Math.floor(Math.log10(ideal))
  const tick = Math.ceil(ideal / magnitude * 2) / 2 * magnitude
  return tick * 4
}

function Timeline({ plan, result, basis }: Props) {
  const ref = useRef<HTMLCanvasElement>(null)
  const [selected, select] = useState<number | null>(null)
  const [width, setWidth] = useState(0)
  const { points } = result
  const years = plan.end - plan.age
  const toX = (age: number) => (age - plan.age) / years
  const upper = chartScale(Math.max(...points.map(p => p.p90 * adjust(plan, basis, p.age))))
  const unit = upper >= 10000 ? 10000 : 1
  const marker = toX(plan.retirement)
  const index = selected === null ? null : Math.max(0, Math.min(years, selected - plan.age))
  const point = index === null ? null : points[index]
  const ticks = Math.min(years, width < 440 ? 4 : 6)
  const ages = Array.from({ length: ticks + 1 }, (_, i) => plan.age + Math.round(i * years / ticks))

  useEffect(() => {
    const canvas = ref.current!
    const observer = new ResizeObserver(() => {
      const { width: w, height: h } = canvas.getBoundingClientRect()
      if (!w || !h) return
      setWidth(w)
      const dpr = window.devicePixelRatio || 1
      canvas.width = Math.round(w * dpr)
      canvas.height = Math.round(h * dpr)
      const ctx = canvas.getContext('2d')!
      ctx.scale(dpr, dpr)
      const coords = (p: Point, key: Band): [number, number] => [
        (p.age - plan.age) / years * w,
        h * (1 - p[key] * adjust(plan, basis, p.age) / upper),
      ]
      function area(top: Band, bottom: Band, color: string) {
        ctx.beginPath()
        for (const p of points) ctx.lineTo(...coords(p, top))
        for (let i = years; i >= 0; i--) ctx.lineTo(...coords(points[i], bottom))
        ctx.closePath()
        ctx.fillStyle = color
        ctx.fill()
      }
      area('p90', 'p10', 'rgba(50,124,255,.13)')
      area('p75', 'p25', 'rgba(50,124,255,.22)')
      ctx.beginPath()
      ctx.lineJoin = 'round'
      for (const p of points) ctx.lineTo(...coords(p, 'median'))
      ctx.strokeStyle = '#215cee'
      ctx.lineWidth = 3
      ctx.stroke()
    })
    observer.observe(canvas)
    return () => observer.disconnect()
  }, [points, plan, years, upper, basis])

  const dot = (p: Point) => `${100 - p.median * adjust(plan, basis, p.age) / upper * 100}%`
  return <>
    <div className="legend">
      <span><i className="line" />{tr("중앙값")}</span>
      <span><i className="inner-band" />{tr("중간 50%")}</span>
      <span><i className="outer-band" />{tr("중간 80%")}</span>
      <span className="chart-unit">{tr("단위 · ")}{unit === 1 ? tr("만 원") : tr("억 원")}</span>
    </div>
    <div className="plot">
      {[0, 1, 2, 3, 4].map(i =>
        <div key={i} className="gridline" style={{ bottom: i * 25 + '%' }}>
          <span>{Number((upper / unit * i / 4).toPrecision(4)).toLocaleString(localeTag())}</span>
        </div>)}
      <canvas ref={ref} aria-hidden="true" />
      {ages.map(age => <span key={age} className="age-tick" style={{ left: toX(age) * 100 + '%' }}>{age}{tr("세")}</span>)}
      <div className="retire-line" style={{ left: marker * 100 + '%' }}>
        <i style={{ top: dot(points[plan.retirement - plan.age]) }} />
      </div>
      <b className="retire-label" style={{ left: `clamp(34px, ${marker * 100}%, 100% - 34px)` }}>
        {plan.retirement}{tr("세 은퇴")}</b>
      <input type="range" className="chart-input" aria-label={tr("나이별 자산 확인")} min={plan.age} max={plan.end}
        aria-valuetext={point ? tr("{0}세 중앙값 {1} 원", point.age, money(point.median * adjust(plan, basis, point.age))) : undefined}
        value={point?.age ?? plan.retirement}
        onChange={e => select(Number(e.target.value))}
        onFocus={() => select(plan.retirement)} onBlur={() => select(null)}
        onPointerMove={event => {
          const box = event.currentTarget.getBoundingClientRect()
          select(plan.age + Math.round((event.clientX - box.left) / box.width * years))
        }}
        onPointerLeave={e => { if (e.pointerType === 'mouse') select(null) }}
        onKeyDown={e => { if (e.key === 'Escape') select(null) }} />
      {point && <>
        <div className="cursor-line" style={{ left: toX(point.age) * 100 + '%' }}>
          <i style={{ top: dot(point) }} />
        </div>
        <div className="tooltip" style={toX(point.age) > 0.5
          ? { right: `min(100% - 166px, ${(1 - toX(point.age)) * 100}% + 12px)` }
          : { left: `min(100% - 166px, ${toX(point.age) * 100}% + 12px)` }}>
          <strong>{point.age}{tr("세")}</strong>
          {bands.map(([key, label]) => <div key={key}><span>{label}</span>
            <b>{money(point[key] * adjust(plan, basis, point.age))}{tr(" 원")}</b></div>)}
        </div>
      </>}
    </div>
  </>
}

export default function Chart({ plan, result, basis }: Props) {
  const [table, toggle] = useState(false)
  return <section className="panel chart-panel">
    <div className="section-title">
      <h2>{tr("나이별 자산 전망")}</h2>
      <div className="icon-tabs">
        <button aria-label={tr("그래프 보기")} aria-pressed={!table} onClick={() => toggle(false)}><ChartNoAxesCombined /></button>
        <button aria-label={tr("표 보기")} aria-pressed={table} onClick={() => toggle(true)}><Table2 /></button>
      </div>
    </div>
    {table ? <div className="table-wrap" tabIndex={0}>
      <table>
        <thead><tr><th>{tr("나이")}</th><th>{tr("하위 10%")}</th><th>{tr("중앙값")}</th><th>{tr("상위 10%")}</th></tr></thead>
        <tbody>{result.points.map(p => <tr key={p.age} className={p.age === plan.retirement ? 'highlight' : ''}>
          <th>{p.age}{tr("세")}</th>
          {([p.p10, p.median, p.p90]).map((value, i) =>
            <td key={i}>{money(value * adjust(plan, basis, p.age))}{tr(" 원")}</td>)}
        </tr>)}</tbody>
      </table>
    </div> : <Timeline plan={plan} result={result} basis={basis} />}
    <div className="chart-bottom">
      <span><i />{plan.retirement}{tr("세 은퇴 시점의 중간 80% 범위")}</span>
      <strong>{['p10', 'p90'].map(key => money(result.points[plan.retirement - plan.age][key as Band] *
        adjust(plan, basis, plan.retirement)) + tr(" 원")).join(' ~ ')}</strong>
    </div>
  </section>
}
