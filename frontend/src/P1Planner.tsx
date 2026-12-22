import MoneyInput from './MoneyInput'
import {displayDate} from './i18n'
import {systemText} from './systemText'
import { localized, t as tr } from './i18n'
import { p1Error } from './p1Types'
import { useEffect, useState } from 'react'
import { api } from './hostedApi'
import type { Workbook } from './ledgerDraft'
import V2Editor, { Matrix } from './V2Editor'
import { type Assumption, type Preview, type Plan, type Timing, type Analysis, classes, won, reasonLabel } from './p1Types'
import { downloadJson } from './download'
import { jsonBytes, ledgerBytesLimit } from './ledgerBackup'

const presets: Record<string,number[]>={stable:[4000,3500,1000,1500],balanced:[2000,3000,2000,3000],growth:[1000,1500,3000,4500]}
const names=localized(['현금·예적금','채권','국내주식','해외주식'])
export default function P1Planner({onPlan,onDirty}:{onPlan:(plan:Plan)=>void,onDirty?:(dirty:boolean)=>void}) {
  const [sets,setSets]=useState<Assumption[]>([])
  const [assumption,setAssumption]=useState<Assumption>()
  const [mode,setMode]=useState<'quick'|'detailed'>('quick')
  const [unit,setUnit]=useState(10000)
  const [financial,setFinancial]=useState(0)
  const [ownsHome,setOwnsHome]=useState(false)
  const [home,setHome]=useState(0)
  const [includesHome,setIncludesHome]=useState(false)
  const [pension,setPension]=useState(0)
  const [includesPension,setIncludesPension]=useState(false)
  const [confirmed,setConfirmed]=useState(false)
  const [debt,setDebt]=useState(0)
  const [allocation,setAllocation]=useState<number[]>()
  const [choice,setChoice]=useState('')
  const [timing,setTiming]=useState<Timing>({retirement_in_years:10,retirement_years:25,monthly_saving_krw:0,monthly_spending_krw:0,national_pension_monthly_krw:null,national_pension_starts_in_years:null})
  const [draft,setDraft]=useState<Workbook>()
  const [revision,setRevision]=useState<string|null>(null)
  const [bound,setBound]=useState('')
  const [preview,setPreview]=useState<Preview>()
  const [stamp,setStamp]=useState('')
  const [excluded,setExcluded]=useState<string[]>([])
  const [currentCost,setCurrentCost]=useState(false)
  const [earlyPension,setEarlyPension]=useState(false)
  const [earlyAck,setEarlyAck]=useState(false)
  const [formDirty,setFormDirty]=useState(false)
  const [matrixPending,setMatrixPending]=useState(false)
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const [analysis,setAnalysis]=useState<Analysis>()
  const signature=JSON.stringify({mode,financial,ownsHome,home,includesHome,pension,includesPension,debt,allocation,timing,draft:mode==='detailed'?draft:null,revision:mode==='detailed'?revision:null,assumption,excluded,currentCost,earlyPension,earlyAck})
  const denominator=financial-(includesHome?home:0)-(includesPension?pension:0)
  const stale=Boolean(preview && stamp!==signature)
  useEffect(()=>{let active=true;api<{sets:Assumption[]}>('/assumptions').then(result=>{if(active){setSets(result.sets);setAssumption(result.sets[0])}}).catch(()=>{if(active)setError(tr("가정 세트를 읽지 못했습니다. 입력을 보존합니다. 다시 열어 주세요."))});return()=>{active=false}},[])
  async function perform(work:()=>Promise<void>) {if(busy)return;setBusy(true);setError('');try{await work()}catch(reason){setError(p1Error(reason))}finally{setBusy(false)}}
  async function build() {
    await perform(async()=>{
      if(!assumption)throw new Error(tr("가정 세트를 먼저 읽어 주세요."))
      if(matrixPending)throw new Error(tr("편집 중인 상관행렬을 검증·반영하거나 취소하세요."))
      let result:Preview
      if(mode==='quick'){
        if(!allocation || !confirmed || allocation.reduce((a,b)=>a+b,0)!==10000)throw new Error(tr("예시 배분을 직접 선택하고 합계 100%와 포함 여부를 확인하세요."))
        result=await api<Preview>('/planner/quick','POST',{as_of:new Date().toISOString().slice(0,10),financial_total_krw:financial,owns_home:ownsHome,home_value_krw:ownsHome?home:null,financial_includes_home:ownsHome&&includesHome,pension_balance_krw:pension,financial_includes_pension:includesPension,debt_total_krw:debt,allocation_bps:allocation,timing,assumption_set:assumption})
      }else{
        if(!draft || formDirty)throw new Error(tr("상세 항목을 먼저 초안에 반영하세요."))
        const data={workspace:draft,revision,timing,assumption_set:assumption,excluded_asset_ids:excluded,assume_current_cost:currentCost,early_pension_withdrawal:earlyPension,early_pension_acknowledged:earlyAck}
        if(jsonBytes(data)>ledgerBytesLimit)throw new Error(tr("전망 미리보기 요청은 16MiB 이하여야 합니다."))
        result=await api<Preview>('/planner/preview','POST',data)
      }
      if(mode==='quick'&&result.workspace){setDraft(result.workspace);setRevision(null)}
      setPreview(result);setAnalysis(result.analysis);setStamp(signature);onPlan(result.forecast);onDirty?.(false)
    })
  }
  const money=(label:string,value:number|null,change:(value:number)=>void)=><label>{label} ({unit===1?tr("원"):tr("만원")})<MoneyInput type="number" min={0} max={100_000_000_000/unit} step={1/unit} value={value===null?'':value/unit} onValueChange={raw=>change(Math.round(Number(raw)*unit))}/></label>
  return <section className="panel hosted-panel p1-panel">
    <h2>{tr("자산군별 간편·상세 입력")}</h2>
    <p>{tr("가상 가정에 따른 추정입니다. 배분 예시는 상품·비중 추천이나 수익 보장이 아닙니다. 자가는 순자산에 포함되며 기존 은퇴 전망의 지출 재원에서 제외합니다.")}</p>
    <div className="row-actions"><button aria-pressed={mode==='quick'} onClick={()=>setMode('quick')}>{tr("간편 입력")}</button><button onClick={()=>{if(!draft){setError(tr("먼저 간편 전망 입력을 만들거나 저장 장부를 연결하세요."));return}setMode('detailed')}}>{tr("상세 입력으로 바꾸기")}</button><button onClick={()=>perform(async()=>{if(draft&&!window.confirm(tr("현재 상세 초안을 저장 장부로 바꿀까요?")))return;const saved=await api<{workspace:Workbook|null,revision:string|null}>('/workspace');if(!saved.workspace || saved.workspace.version!==2)throw new Error(tr("내 장부에서 v2 변환 후 저장하세요."));setDraft(saved.workspace);setRevision(saved.revision);setBound(JSON.stringify(saved.workspace));setMode('detailed');setFormDirty(false);setAnalysis(undefined)})}>{tr("저장 장부 연결")}</button></div>
    <fieldset disabled={busy} onChange={()=>onDirty?.(true)}>
    <label>{tr("입력 금액 단위")}<select value={unit} onChange={e=>setUnit(Number(e.target.value))}><option value={1}>{tr("원")}</option><option value={10000}>{tr("만원")}</option></select></label>
    {mode==='quick' ? <>
      <div className="hosted-form">{money(tr("금융자산 총액"),financial,setFinancial)}<label>{tr("자가 있음")}<input type="checkbox" checked={ownsHome} onChange={e=>{setOwnsHome(e.target.checked);if(!e.target.checked){setIncludesHome(false);setHome(0)}setConfirmed(false)}}/></label>{ownsHome&&<>{money(tr("자가 추정가"),home,setHome)}<label>{tr("위 총액에 자가 추정가가 포함되어 있음")}<input type="checkbox" checked={includesHome} onChange={e=>{setIncludesHome(e.target.checked);setConfirmed(false)}}/></label></>}{money(tr("연금계좌 잔액 (별도 분리 입력)"),pension,setPension)}<label>{tr("위 금융자산 총액에 연금계좌 잔액이 포함되어 있음")}<input type="checkbox" checked={includesPension} onChange={e=>{setIncludesPension(e.target.checked);setConfirmed(false)}}/></label>{money(tr("부채 총액"),debt,setDebt)}</div>
      <p>{tr("배분 분모: ")}{won(denominator)}{tr(" · 위 총액에서 포함 체크한 자가·연금 잔액을 빼고 일반 금융자산만 배분합니다. 연금 잔액 ")}{won(pension)}{tr("은 내부 구성 확인 전 별도로 제외합니다. 현금·예적금 예시는 약정 미입력 현금, 채권 예시는 국내채권으로 추정합니다.")}</p>
      <label>{tr("자가·연금 포함 여부와 분모를 확인했습니다")}<input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/></label>
      <label>{tr("예시 배분 선택 (기본 선택 없음)")}<select value={choice} onChange={e=>{setChoice(e.target.value);setAllocation(presets[e.target.value]?[...presets[e.target.value]]:e.target.value==='custom'?[0,0,0,0]:undefined)}}><option value="">{tr("직접 선택하세요")}</option><option value="stable">{tr("안정형 예시 40/35/10/15")}</option><option value="balanced">{tr("균형형 예시 20/30/20/30")}</option><option value="growth">{tr("성장형 예시 10/15/30/45")}</option><option value="custom">{tr("직접 조정")}</option></select></label>
      {allocation&&<><p role="status">{tr("비중 합계 ")}{allocation.reduce((a,b)=>a+b,0)/100}% {allocation.reduce((a,b)=>a+b,0)!==10000&&tr("· 100%가 필요합니다.")}</p><div className="hosted-form">{allocation.map((value,i)=><label key={i}>{names[i]} {value/100}%<input type="range" min={0} max={10000} step={1} value={value} onChange={e=>{setChoice('custom');setAllocation(allocation.map((v,j)=>i===j?Number(e.target.value):v))}}/><input aria-label={names[i]+tr(" 비중 %")} type="number" min={0} max={100} step={.01} value={value/100} onChange={e=>{setChoice('custom');setAllocation(allocation.map((v,j)=>i===j?Math.round(Number(e.target.value)*100):v))}}/></label>)}</div></>}
    </>:draft&&<><p>{tr("장부 기준일 ")}{displayDate(draft.as_of)}{tr(" · 리비전 ")}{revision??tr("간편 입력의 미저장 초안")} {bound&&bound!==JSON.stringify(draft)&&tr("· 입력 변경됨 (저장본과 다른 초안)")}</p><V2Editor scenarioDraft book={draft} change={value=>{setDraft(value);setAnalysis(undefined)}} formChanged={setFormDirty}/><label>{tr("취득원가를 현재가로 가정 (명시 선택, 세후 엔진 미지원)")}<input type="checkbox" checked={currentCost} onChange={e=>setCurrentCost(e.target.checked)}/></label><label>{tr("연금 수령 전 인출을 검토")}<input type="checkbox" checked={earlyPension} onChange={e=>{setEarlyPension(e.target.checked);setEarlyAck(false)}}/></label>{earlyPension&&<><p role="alert">{tr("조기 인출에는 세금·불이익이 있을 수 있습니다. 기존 엔진은 이를 계산하지 않아 연금 잔액을 제외합니다.")}</p><label>{tr("연금 조기 인출 불이익과 전망 제외를 확인했습니다")}<input type="checkbox" checked={earlyAck} onChange={e=>setEarlyAck(e.target.checked)}/></label></>}<h3>{tr("전망 제외 선택")}</h3><p>{tr("코인·기타 대안은 가정 입력 또는 제외를 직접 선택하세요. 제한 자산은 선택과 관계없이 제외됩니다.")}</p>{draft.assets.map(a=><label key={String(a.id)}>{String(a.name)} · {classes[String(a.asset_class)]}<input type="checkbox" checked={excluded.includes(String(a.id))} onChange={e=>setExcluded(e.target.checked?[...excluded,String(a.id)]:excluded.filter(id=>id!==a.id))}/>{tr("전망에서 제외")}</label>)}</>}
    <h3>{tr("전망 기간과 현금흐름")}</h3><p>{tr("금액은 현재 구매력 기준입니다. 은퇴 전 적립과 은퇴 후 지출을 분리합니다. 전체 기간 60년·8슬리브·5백만 작업 상한을 넘으면 명확히 거부합니다.")}</p><div className="hosted-form"><label>{tr("은퇴까지 남은 연수")}<input type="number" min={0} max={59} value={timing.retirement_in_years} onChange={e=>setTiming({...timing,retirement_in_years:Number(e.target.value)})}/></label><label>{tr("은퇴 후 전망 연수")}<input type="number" min={1} max={60} value={timing.retirement_years} onChange={e=>setTiming({...timing,retirement_years:Number(e.target.value)})}/></label>{money(tr("월 적립액"),timing.monthly_saving_krw,value=>setTiming({...timing,monthly_saving_krw:value}))}{money(tr("은퇴 후 월 지출"),timing.monthly_spending_krw,value=>setTiming({...timing,monthly_spending_krw:value}))}{money(tr("국민연금 월 예상 수령액 (선택)"),timing.national_pension_monthly_krw,value=>setTiming({...timing,national_pension_monthly_krw:value}))}<label>{tr("국민연금 수령까지 남은 연수 (선택)")}<input type="number" min={0} max={59} value={timing.national_pension_starts_in_years??''} onChange={e=>setTiming({...timing,national_pension_starts_in_years:e.target.value===''?null:Number(e.target.value)})}/></label></div>
    {assumption&&<AssumptionEditor value={assumption} baseline={sets.find(s=>s.preset===assumption.preset)??sets[0]} sets={sets} change={setAssumption} onPending={setMatrixPending}/>}
    <button onClick={build} disabled={!assumption||formDirty||matrixPending}>{tr("전망 입력 만들기")}</button>
    {error&&<p role="alert">{systemText(error)}</p>}
    {stale&&<p role="status">{tr("입력 변경됨 · 이전 전망 입력을 사용 중입니다. 전망 입력을 다시 만드세요.")}</p>}
    {preview&&<><h3>{tr("입력 검증 결과")}</h3>{preview.warnings.map((warning,i)=><p role="alert" key={i}>{systemText(warning)}</p>)}<p>{tr("가정 ")}{preview.forecast.assumption_set?.version}{tr(" · 물가 ")}{preview.forecast.inflation_bps/100}{tr("% · 세전 · 세제 needs_rule · 기준일 ")}{preview.forecast.input_context?.ledger_as_of}</p><ul>{preview.forecast.assets.map(a=><li key={a.label}>{a.label} · {won(a.initial_krw)}{tr(" · 기대수익 ")}{a.annual_return_bps/100}{tr("% · 변동성 ")}{a.annual_volatility_bps/100}%</li>)}</ul><p>{tr("부채 준비금 ")}{won(preview.forecast.input_context?.debt_reserve_krw??0)}{tr(" · 전망 제외 ")}{won(preview.excluded.reduce((sum,r)=>sum+(r.value_krw??0),0))}</p><ul>{preview.excluded.map((row,i)=><li key={i}>{row.asset_id} · {won(row.value_krw)} · {row.reasons.map(r=>reasonLabel[r]??r).join(', ')}</li>)}</ul>{analysis&&<Matrix analysis={analysis}/>}<p>{tr("아래의 ‘전망 실행’으로 기존 엔진을 실행하세요. 자가 가격 상승은 이 전망의 지출 충당률에 포함되지 않습니다.")}</p><button disabled={stale||!preview.workspace} onClick={()=>{setDraft(preview.workspace);setRevision(null);setBound('');setMode('detailed');setFormDirty(false)}}>{tr("간편 값을 상세 초안으로 전환")}</button><button disabled={stale} onClick={()=>{const book=mode==='detailed'?draft:preview.workspace;if(!book)return;window.dispatchEvent(new CustomEvent('wealthlens:copy-ledger-draft',{detail:book}));downloadJson('wealthlens-v2-draft.json',JSON.stringify({workspace:book,metadata:{schema_version:2,exported_at:new Date().toISOString(),app_version:'0.1.0'}}));}}>{tr("장부 초안으로 복사")}</button><p>{tr("복사는 장부 탭의 초안에만 적용하며 서버 저장은 별도입니다. 기존 초안이 있으면 확인합니다. JSON 초안도 다운로드합니다.")}</p></>}
    </fieldset>
  </section>
}
function AssumptionEditor({value,baseline,sets,change,onPending}:{value:Assumption,baseline?:Assumption,sets:Assumption[],change:(value:Assumption)=>void,onPending:(value:boolean)=>void}) {
 const [matrix,setMatrix]=useState('')
 const [error,setError]=useState('')
 return <details><summary>{tr("가정 편집 · ")}{value.version}{tr(" · 기본값과 다른 값 표시")}</summary><p>{value.source_name}{tr(" · 기준 ")}{displayDate(value.as_of)}{tr(" · 검토 ")}{value.reviewed_at} · {value.horizon_years}{tr("년 · 연율·원화·명목·세전·산술 총수익, 비용 별도")}</p><a href={value.source_url} target="_blank" rel="noreferrer">{tr("가정 참고 출처")}</a><p>{value.notes}</p><label>{tr("가정 민감도 (배분 추천 아님)")}<select value={value.preset} onChange={e=>{const next=sets.find(s=>s.preset===e.target.value);if(next){change(structuredClone(next));setMatrix('');onPending(false)}}}>{sets.map(s=><option key={s.preset} value={s.preset}>{({reference:tr("기준"),conservative:tr("보수"),optimistic:tr("낙관")} as Record<string,string>)[s.preset]}</option>)}{value.preset==='custom'&&<option value="custom">{tr("사용자 변경")}</option>}</select></label><label>{tr("물가 %")}<input type="number" min={value.advanced_negative_inflation?-10:0} max={10} step={.01} value={value.inflation_bps/100} onChange={e=>change({...value,preset:'custom',inflation_bps:Math.round(Number(e.target.value)*100)})}/></label><label>{tr("고급: 음수 물가 가정 허용 (기존 엔진 실행은 제한)")}<input type="checkbox" checked={Boolean(value.advanced_negative_inflation)} onChange={e=>change({...value,advanced_negative_inflation:e.target.checked})}/></label><div className="table-wrap"><table><thead><tr><th>{tr("슬리브")}</th><th>{tr("기대수익 %")}</th><th>{tr("변동성 %")}</th><th>{tr("상관 키")}</th><th>{tr("상태")}</th></tr></thead><tbody>{value.sleeves.map((s,i)=>{const original=baseline?.sleeves.find(a=>a.key===s.key);return <tr key={s.key}><th>{s.key}</th>{(['annual_return_bps','annual_volatility_bps'] as const).map((key,j)=><td key={key}><input aria-label={s.key+(j===0?tr(" 기대수익 %"):tr(" 변동성 %"))} type="number" min={j===0?-20:0} max={j===0?30:80} step={.01} value={s[key]===null?'':s[key]/100} onChange={e=>change({...value,preset:'custom',sleeves:value.sleeves.map((row,k)=>k===i?{...row,[key]:e.target.value===''?null:Math.round(Number(e.target.value)*100),income_return_bps:null,price_return_bps:null}:row)})}/></td>)}<td><select aria-label={s.key+tr(" 상관 키")} value={s.correlation_key??''} onChange={e=>change({...value,preset:'custom',sleeves:value.sleeves.map((row,k)=>k===i?{...row,correlation_key:e.target.value||null}:row)})}><option value="">{tr("미입력")}</option>{value.correlation_keys.map(k=><option key={k}>{k}</option>)}</select></td><td>{JSON.stringify(s)!==JSON.stringify(original)?tr("사용자 변경"):tr("기본값")}{s.key.includes('equity')&&s.annual_return_bps!==null&&(s.annual_return_bps>1200||(s.annual_volatility_bps??0)<500)&&tr(" · 장기 가정으로 이례적")}</td></tr>})}</tbody></table></div><label>{tr("상관행렬 JSON (bp, 키 순서: ")}{value.correlation_keys.join(', ')})<textarea rows={5} value={matrix||JSON.stringify(value.correlations_bps)} onChange={e=>{setMatrix(e.target.value);onPending(true)}}/></label><button onClick={async()=>{try{const next={...value,preset:'custom',correlations_bps:JSON.parse(matrix||JSON.stringify(value.correlations_bps))};const result=await api<{assumption_set:Assumption,warnings:string[]}>('/assumptions/validate','POST',next);change(result.assumption_set);setError(result.warnings.join(' · '));setMatrix('');onPending(false)}catch(reason){setError(p1Error(reason))}}}>{tr("가정·상관 검증 후 반영")}</button>{matrix&&<><p role="status">{tr("상관 편집 미반영 · 검증 후 전망에 반영하세요.")}</p><button onClick={()=>{setMatrix('');onPending(false)}}>{tr("상관 편집 취소")}</button></>}{error&&<p role="alert">{systemText(error)}</p>}</details>
}
