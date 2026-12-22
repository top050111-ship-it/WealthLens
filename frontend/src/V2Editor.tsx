import MoneyInput from './MoneyInput'
import {currency,language} from './i18n'
import {systemText} from './systemText'
import { localized, t as tr, localeTag } from './i18n'
import { p1Error } from './p1Types'
import { useState } from 'react'
import { api } from './hostedApi'
import type { Workbook, Pane, Values } from './ledgerDraft'
import { paneLimits, ledgerPanes } from './ledgerDraft'
import { asRow, asValues, classes, wrappers, subclasses, statusLabel, reasonLabel, type Row } from './p1Types'

type Field = {key: string, label: string, type?: 'date' | 'number' | 'boolean', choices?: Record<string,string>, required?: boolean, money?: boolean, min?: number}
const text = (key: string,label: string,required = false): Field => ({key,label,required})
const num = (key: string,label: string,money = false,min = 0): Field => ({key,label,type:'number',money,min})
const day = (key: string,label: string,required = false): Field => ({key,label,type:'date',required})
const select = (key: string,label: string,choices: Record<string,string>,required = false): Field => ({key,label,choices,required})
const bool = (key: string,label: string): Field => ({key,label,type:'boolean'})
const terms:Record<string,string>=localized({L0:'L0 즉시',L1:'L1 단기 매매',L2:'L2 만기·법적 제한',L3:'L3 비유동',LX:'LX 지출 사용 불가',demand:'입출금',money_market:'단기 금융상품',fixed:'고정금리',variable:'변동금리',regular:'정액 적립',flexible:'자유 적립',stock:'개별 주식',equity_fund:'주식형 펀드',hedged:'환헤지',unhedged:'환노출',short:'단기',intermediate:'중기',long:'장기',balanced:'혼합형',tdf:'목표연도 펀드',apartment:'아파트',house:'주택',residential:'주거용 임대',commercial:'상업용',reit:'리츠',infrastructure:'인프라',gold:'금',crypto:'코인',other:'기타',life:'생명보험',annuity:'연금보험',unknown:'미확인',mortgage:'담보대출',jeonse_loan:'전세대출·보증금 반환 의무',credit_loan:'신용대출',student_loan:'학자금대출',card_installment:'카드 할부',principal:'원금 균등',interest_only:'이자만 납입',bullet:'만기 일시',maturity:'만기 지급',monthly:'월 지급',catalog:'카탈로그 규칙',user_entered:'사용자 입력'})
const list = (values: string[]) => Object.fromEntries(values.map(v => [v,terms[v]??v]))
const get = (row: Row, path: string): unknown => path.split('.').reduce<unknown>((value,key) => value && typeof value === 'object' ? (value as Row)[key] : undefined,row)
const put = (row: Row,path: string,value: unknown): Row => { const next = structuredClone(row); const keys = path.split('.'); let target = next; keys.slice(0,-1).forEach(key => { target[key] ??= {}; target = target[key] as Row }); target[keys.at(-1)!] = value; return next }
const panes: Record<Pane,string> = localized({accounts:'계좌',assets:'보유자산',buckets:'버킷',liabilities:'부채',deposits:'예적금 계약',journal:'저널'})
const legacy: Record<string,string> = {cash:'cash',time_deposit:'deposit',installment_savings:'deposit',kr_equity:'equity',global_equity:'equity',kr_bond:'bond',global_bond:'bond',mixed_fund:'fund',real_estate_primary:'property',real_estate_investment:'property',listed_real_asset:'fund',alternative:'alternative',insurance_surrender:'insurance',unclassified:'fund'}
const labels = localized({purpose:{emergency:'비상금',short_term:'단기 지출',retirement:'은퇴자금',primary_residence:'거주용 주택',other:'기타',unknown:'미확인'}})
function fields(pane: Pane,row: Row,book: Workbook): Field[] {
  const refs = (p: Pane) => Object.fromEntries(book[p].map(r => [String(r.id),String(r.name)]))
  if (pane === 'accounts') return [text('name',tr("계좌 이름"),true),text('institution',tr("금융기관 (모르면 미입력)"),true),select('wrapper_type',tr("세제·법적 계좌"),wrappers,true),day('opened',tr("개설일"),true),day('maturity',tr("계좌 만기")),select('isa_variant',tr("ISA 유형"),{standard:tr("일반형"),reduced:tr("서민·농어민형")}),num('pension_start_age',tr("연금 수령 개시 나이")),day('pension_start_date',tr("연금 수령 개시 예정일")),...['credited_principal','uncredited_principal','retirement_principal','estimated_gains'].map((key,i)=>num('contribution_basis.'+key+'_krw',[tr("세액공제 받은 원금"),tr("세액공제 받지 않은 원금"),tr("퇴직금 원금"),tr("운용손익 추정")][i],true,i===3 ? -100_000_000_000 : 0))]
  if (pane === 'buckets') return [text('name',tr("버킷 이름"),true),select('purpose',tr("버킷 목적"),labels.purpose,true),num('target_krw',tr("버킷 목표액"),true),day('due',tr("버킷 목표일"),true)]
  if (pane === 'liabilities') return [text('name',tr("부채 이름"),true),select('liability_type',tr("부채 종류"),list(['mortgage','jeonse_loan','credit_loan','student_loan','card_installment','other']),true),num('balance_krw',tr("부채 잔액"),true),num('annual_rate_bps',tr("부채 계약금리 (bp)")),num('monthly_payment_krw',tr("월 상환액"),true),day('maturity',tr("부채 만기")),select('linked_asset_id',tr("연결 자산"),refs('assets')),select('rate_type',tr("고정·변동 금리"),list(['fixed','variable','unknown'])),select('repayment_method',tr("상환 방식"),list(['principal','annuity','interest_only','bullet','unknown'])),num('prepayment_fee_bps',tr("중도상환수수료 (bp)"))]
  if (pane === 'deposits') return [select('asset_id',tr("예적금 자산"),Object.fromEntries(book.assets.filter(a=>a.type==='deposit').map(a=>[String(a.id),String(a.name)])),true),day('opens',tr("가입일"),true),day('matures',tr("계약 만기일"),true),num('annual_rate_bps',tr("약정금리 (bp)")),num('principal_krw',tr("예적금 원금"),true),num('monthly_contribution_krw',tr("월 납입액"),true),num('payment_day',tr("납입일 (1~31)")),num('accumulated_contributions_krw',tr("누적 납입액"),true),bool('opening_contribution_included',tr("평가액에 초회 납입 포함")),bool('government_contribution',tr("정부기여금 있음")),select('interest_payment',tr("이자 지급"),list(['maturity','monthly','other','unknown'])),select('tax_method',tr("세금 방식"),list(['catalog','user_entered','unknown'])),num('interest_tax_bps',tr("명시 입력 이자세율 (bp, 모르면 빈칸)")),num('early_termination_rate_bps',tr("중도해지 금리 (bp)"))]
  if (pane === 'journal') return [text('title',tr("저널 제목"),true),text('hypothesis',tr("투자 가설"),true),text('evidence',tr("근거 HTTPS URL")),text('revisit_condition',tr("재검토 조건"),true),day('as_of',tr("관측일"),true),select('conclusion',tr("저널 결론"),{open:tr("진행 중"),supported:tr("지지"),refuted:tr("반박"),insufficient:tr("근거 부족")},true)]
  const cls = String(row.asset_class ?? 'unclassified')
  const base = [text('name',tr("자산 이름"),true),select('account_id',tr("보유 계좌"),refs('accounts'),true),select('bucket_id',tr("목적 버킷"),refs('buckets')),select('asset_class',tr("경제적 자산군"),classes,true),select('subclass',tr("자산 세부 구분"),list(subclasses[cls] ?? [])),select('currency',tr("평가 통화"),{KRW:tr("원화"),USD:tr("달러 (센트 단위)")},true),num('minor_value',tr("평가액 (USD는 센트)"),row.currency!=='USD'),day('valuation_date',tr("평가일"),true),num('cost_basis_krw',tr("취득원가 (모르면 빈칸)"),true),day('acquired_at',tr("취득일")),num('income_yield_bps',tr("소득수익률 (배당·이자·임대, bp)")),num('annual_fee_bps',tr("연간 보수 (bp)")),select('liquidity_override',tr("유동성 override"),list(['L0','L1','L2','L3','LX'])),num('sale_cost_bps',tr("매각 비용 (bp)")),num('sale_delay_months',tr("매각 소요 개월")),select('linked_liability_id',tr("연결 부채"),refs('liabilities')),select('classification_confidence',tr("분류 상태"),{confirmed:tr("확정"),inferred:tr("추정"),needs_review:tr("확인 필요")},true)]
  if (row.currency==='USD') base.push(text('quote.krw_per_usd',tr("달러당 원화 환율")),day('quote.as_of',tr("환율 기준일")),text('quote.source',tr("환율 출처 HTTPS URL")))
  if (cls.includes('equity')) base.push(text('details.security_code',tr("종목코드 (선택)")),text('details.exchange',tr("거래소")),text('details.withholding_country',tr("원천징수 국가 (ISO 2자)")))
  if (cls.includes('bond')) base.push(day('details.bond_maturity',tr("채권 만기")),num('details.ytm_bps',tr("채권 YTM (bp)"),false,-2000),select('details.duration_band',tr("듀레이션 구간"),list(['short','intermediate','long'])),bool('details.fx_hedged',tr("환헤지 여부")))
  if (cls==='mixed_fund') base.push(num('details.tdf_target_year',tr("TDF 목표연도")))
  if (cls.startsWith('real_estate')) base.push(num('details.estimated_value_krw',tr("부동산 추정가"),true),num('details.downsizing_year',tr("매각·다운사이징 연도")),num('details.replacement_housing_krw',tr("대체 주거비 계획"),true))
  if (cls==='real_estate_investment') base.push(num('details.monthly_rent_krw',tr("월 임대료"),true),num('details.vacancy_bps',tr("공실률 (bp)")),num('details.monthly_management_krw',tr("월 관리비"),true))
  if (cls==='insurance_surrender') base.push(num('details.surrender_value_krw',tr("해지환급금"),true),num('details.premiums_paid_krw',tr("납입 보험료"),true),day('details.insurance_maturity',tr("보험 만기")),bool('details.include_in_net_worth',tr("순자산에 보험 포함")))
  return base
}
export default function V2Editor({book,change,formChanged,scenarioDraft=false}: {book: Workbook,change:(value:Workbook)=>void,formChanged?:(dirty:boolean)=>void,scenarioDraft?:boolean}) {
  const [pane,setPane] = useState<Pane>('accounts')
  const [draft,setDraft] = useState<Row>()
  const [index,setIndex] = useState<number>()
  const [unit,setUnit] = useState(1)
  const [error,setError] = useState('')
  const [validating,setValidating] = useState(false)
  const [analysis,setAnalysis] = useState<import('./p1Types').Analysis>()
  const [analysisBook,setAnalysisBook] = useState('')
  const update = (value: Row) => {setDraft(value);formChanged?.(true);setError('')}
  function start(p:Pane, i?:number) {
    if (draft && !window.confirm(tr("편집 중인 항목을 버릴까요?"))) return
    setPane(p);setIndex(i);setError('')
    if (i!==undefined) {setDraft(structuredClone(asRow(book[p][i])));formChanged?.(true);return}
    const id=crypto.randomUUID()
    const defaults: Record<Pane,Row> = {accounts:{id,name:'',institution:tr("미입력"),type:'general',wrapper_type:'general',opened:book.as_of,tax_rule_status:'needs_rule',contribution_basis:{}},assets:{id,name:'',account_id:book.accounts[0]?.id,asset_class:'unclassified',type:'fund',currency:'KRW',minor_value:0,valuation_date:book.as_of,classification_source:'user',classification_confidence:'needs_review',details:{}},buckets:{id,name:'',purpose:'unknown',target_krw:0,due:book.as_of},liabilities:{id,name:'',balance_krw:0,annual_rate_bps:0,monthly_payment_krw:0,liability_type:'other'},deposits:{asset_id:'',opens:book.as_of,matures:'',annual_rate_bps:0,monthly_contribution_krw:0,opening_contribution_included:true,interest_tax_bps:null},journal:{id,version:1,title:'',hypothesis:'',evidence:null,revisit_condition:'',as_of:book.as_of,conclusion:'open'}}
    setDraft(defaults[p]);formChanged?.(true)
  }
  async function apply() {
    if (!draft) return
    setValidating(true)
    try {
      let row=structuredClone(draft)
      if (pane==='accounts') {row.type=row.wrapper_type; if(row.type!=='isa') row.isa_variant=null}
      if (pane==='assets') {row.type=legacy[String(row.asset_class)];row.classification_source='user';if(row.currency==='KRW') row.quote=null}
      const rows=[...book[pane]];if(pane==='journal'&&index!==undefined){row.version=Math.max(...book.journal.filter(r=>r.id===row.id).map(r=>Number(r.version)))+1;rows.push(asValues(row))}else if(index===undefined) rows.push(asValues(row));else rows[index]=asValues(row)
      const next={...book,[pane]:rows}
      const result=await api<{workspace:Workbook,journal_conflict:boolean}>(scenarioDraft?'/planner/validate':'/workspace/validate','POST',scenarioDraft?{workspace:next}:{revision:null,workspace:next})
      if(result.journal_conflict) throw new Error(tr("기존 저널 이력을 먼저 병합하세요."))
      change(result.workspace);setDraft(undefined);formChanged?.(false)
    } catch(reason) {setError(p1Error(reason))} finally {setValidating(false)}
  }
  const queue=book.assets.map((asset,i)=>({asset,i})).filter(({asset})=>asset.classification_confidence==='needs_review')
  return <section className="panel hosted-panel p1-panel">
    <h2>{tr("장부 v2 상세 입력")}</h2><fieldset disabled={validating}>
    <p>{tr("경제적 자산군은 투자 성격, 계좌는 세제·법적 제한, 버킷은 돈의 목적입니다. 연금계좌 내부 상품도 자산군으로 분류하세요. 모르는 항목은 빈칸으로 두세요.")}</p>
    <label>{tr("금액 표시 단위")}<select value={unit} onChange={e=>setUnit(Number(e.target.value))}><option value={1}>{tr("원")}</option><option value={10000}>{tr("만원")}</option></select></label>
    <label>{tr("장부 기준일")}<input type="date" value={book.as_of} onChange={e=>change({...book,as_of:e.target.value})}/></label>
    <div className="hosted-form"><label>{tr("장부 월 생활비 (")}{unit===1?tr("원"):tr("만원")})<MoneyInput type="number" min={0} step={1/unit} value={book.spending_krw===null?'':book.spending_krw/unit} onValueChange={raw=>change({...book,spending_krw:raw===''?null:Math.round(Number(raw)*unit)})}/></label><label>{tr("장부 집중 비중 기준 (bp)")}<input type="number" min={0} max={10000} value={book.concentration_bps??''} onChange={e=>change({...book,concentration_bps:e.target.value===''?null:Number(e.target.value)})}/></label></div>
    <h3>{tr("분류 확인 큐 · ")}{queue.length}{tr("개")}</h3>
    {queue.length===0 ? <p>{tr("분류 확인 필요 항목이 없습니다.")}</p> : <ul>{queue.map(({asset,i})=><li key={String(asset.id)}>{String(asset.name)}{tr(" · 확인 필요 · 국내/해외·자가/투자·펀드 구성을 확인하세요. ")}<button onClick={()=>start('assets',i)}>{tr("분류 확인 ")}{String(asset.name)}</button></li>)}</ul>}
    <div className="row-actions">{ledgerPanes.map(p=><button key={p} onClick={()=>{if(draft && !window.confirm(tr("편집 중인 항목을 버릴까요?")))return;setDraft(undefined);formChanged?.(false);setPane(p)}} aria-pressed={pane===p}>{panes[p]}</button>)}</div>
    <p>{tr("저널 편집은 기존 이력을 유지하고 새 버전을 뒤에 추가합니다. 저널은 삭제할 수 없습니다.")}</p>
    <ul>{book[pane].map((row,i)=><li key={String(row.id??row.asset_id)+i}>{String(row.name??row.title??row.asset_id)} {pane==='assets' && `· ${classes[String(row.asset_class)]} · ${statusLabel(row.classification_confidence)}`} <button onClick={()=>start(pane,i)}>{tr("편집 ")}{String(row.name??row.asset_id)}</button><button disabled={pane==='journal'} onClick={()=>{if(draft)return setError(tr("항목 편집을 먼저 끝내세요."));if(!window.confirm(tr("연결을 검증한 뒤 항목을 초안에서 삭제할까요?")))return;void (async()=>{try{const next={...book,[pane]:book[pane].filter((_,j)=>j!==i)};const result=await api<{workspace:Workbook}>(scenarioDraft?'/planner/validate':'/workspace/validate','POST',scenarioDraft?{workspace:next}:{revision:null,workspace:next});change(result.workspace)}catch(reason){setError(p1Error(reason))}})()}}>{tr("삭제 ")}{String(row.name??row.asset_id)}</button></li>)}</ul>
    <button disabled={book[pane].length>=paneLimits[pane]} onClick={()=>start(pane)}>{tr("새 ")}{panes[pane]}{tr(" 추가")}</button>
    {draft && <div className="hosted-form" role="group" aria-label={tr("v2 항목 편집")}>
      {fields(pane,draft,book).map(field=>{const value=get(draft,field.key);const scale=field.money?unit:1;return <label key={field.key}>{field.label}{field.money && ` (${unit===1?tr("원"):tr("만원")})`}{field.choices ? <select value={String(value??'')} required={field.required} onChange={e=>{let next=put(draft,field.key,e.target.value||null);if(field.key==='asset_class')next={...next,subclass:null};update(next)}}><option value="">{tr("선택·미입력")}</option>{Object.entries(field.choices).map(([v,label])=><option key={v} value={v}>{label}</option>)}</select> : field.type==='boolean' ? <select value={value===true?'true':value===false?'false':['government_contribution','details.fx_hedged'].includes(field.key)?'':'true'} onChange={e=>update(put(draft,field.key,e.target.value===''?null:e.target.value==='true'))}>{['government_contribution','details.fx_hedged'].includes(field.key)&&<option value="">{tr("모름")}</option>}<option value="true">{tr("예")}</option><option value="false">{tr("아니오")}</option></select> : <MoneyInput grouped={Boolean(field.money)||field.key==='quote.krw_per_usd'} type={field.type??'text'} value={typeof value==='number'?value/scale:String(value??'')} min={field.min===undefined?undefined:field.min/scale} step={field.key==='quote.krw_per_usd'?'any':field.money?1/scale:1} required={field.required} onValueChange={raw=>update(put(draft,field.key,raw===''?(field.required?'':null):field.type==='number'?Math.round(Number(raw)*scale):raw))}/>}{field.key==='cost_basis_krw'&&(value===null||value===undefined)&&<small>{tr("cost_basis_missing · 세후 전망 제한")}</small>}{field.key==='quote.krw_per_usd'&&!value&&<small>{tr("환율 없음 · 원화 집계 불가")}</small>}</label>})}
      {pane==='assets' && <><p>{tr("원가 미입력: cost_basis_missing · 세후 전망 제한. 규칙 없으면 needs_rule. USD 환율 미입력: 원화 집계 불가. 자가 매각 계획에 대체 주거비가 없으면 전망 연결 시 경고합니다. 매각 계획은 기록만 보존하며, 기존 엔진에서는 매각 사건을 실행할 수 없어 부동산을 제외합니다.")}</p><Lookthrough value={draft.lookthrough_allocations} change={value=>update({...draft,lookthrough_allocations:value})}/></>}
      {pane==='accounts' && <p>{tr("세제 needs_rule · 연금 개시일을 모르면 인출 제한을 유지합니다. 기여 원금을 모르면 0 대신 빈칸으로 두세요.")}</p>}
      <button onClick={apply}>{tr("항목을 초안에 반영")}</button><button onClick={()=>{setDraft(undefined);formChanged?.(false);setError('')}}>{tr("항목 편집 취소")}</button>
    </div>}
    {error && <p role="alert">{systemText(error)}</p>}
    <button disabled={Boolean(draft)} onClick={async()=>{try{const result=await api<{analysis:import('./p1Types').Analysis}>('/planner/analyze','POST',{workspace:book});setAnalysis(result.analysis);setAnalysisBook(JSON.stringify(book))}catch(reason){setError(reason instanceof Error?reason.message:tr("집계 실패"))}}}>{tr("자산군 × 계좌 매트릭스 확인")}</button>
    {analysis && (analysisBook!==JSON.stringify(book)?<p role="status">{tr("입력 변경됨 · 매트릭스를 다시 확인하세요.")}</p>:<Matrix analysis={analysis}/>)}
  </fieldset></section>
}
function Lookthrough({value,change}:{value:unknown,change:(value:unknown)=>void}) {
  const rows=Array.isArray(value)?value as Row[]:[]
  const total=rows.reduce((sum,row)=>sum+Number(row.weight_bps??0),0)
  return <fieldset><legend>{tr("펀드 구성 look-through (선택)")}</legend><p>{tr("구성 비중 합계 ")}{total/100}% {rows.length>0 && total!==10000 && tr("· 합계 100% 필요")}</p>{rows.map((row,i)=><div className="hosted-form" key={i}><label>{tr("구성 자산군 ")}{i+1}<select value={String(row.asset_class)} onChange={e=>change(rows.map((r,j)=>j===i?{...r,asset_class:e.target.value,subclass:null}:r))}>{Object.entries(classes).map(([key,name])=><option key={key} value={key}>{name}</option>)}</select></label><label>{tr("구성 세부 구분 ")}{i+1}<select value={String(row.subclass??'')} onChange={e=>change(rows.map((r,j)=>j===i?{...r,subclass:e.target.value||null}:r))}><option value="">{tr("미입력")}</option>{subclasses[String(row.asset_class)].map(key=><option key={key}>{key}</option>)}</select></label><label>{tr("구성 비중 % ")}{i+1}<input type="number" min={.01} max={100} step={.01} value={Number(row.weight_bps)/100} onChange={e=>change(rows.map((r,j)=>j===i?{...r,weight_bps:Math.round(Number(e.target.value)*100)}:r))}/></label><button onClick={()=>change(rows.length===1?null:rows.filter((_,j)=>j!==i))}>{tr("구성 삭제 ")}{i+1}</button></div>)}<button disabled={rows.length>=14} onClick={()=>change([...rows,{asset_class:'cash',subclass:null,weight_bps:rows.length?1:10000}])}>{tr("구성 자산 추가")}</button></fieldset>
}
export function Matrix({analysis:a}:{analysis:import('./p1Types').Analysis}) {
  return <><p>{tr("순자산 ")}{wonLocal(a.net_worth_krw)}{tr(" · 유동 금융자산 ")}{wonLocal(a.liquid_financial_assets_krw)}{tr(" · 은퇴 지출 가능 자산 ")}{wonLocal(a.retirement_spendable_assets_krw)}{tr(" · 비상금 버퍼 ")}{wonLocal(a.emergency_buffer_krw)}</p>{a.reconciliation&&<p>{tr("합계 검증 ")}{a.reconciliation.balanced?tr("일치"):tr("불일치")}{tr(" · 매트릭스 − 순자산 ")}{wonLocal(a.reconciliation.matrix_minus_net_worth_krw)}{tr(" (부채 + 순자산 제외 ")}{wonLocal(a.reconciliation.net_worth_opt_out_krw)}{tr(") · 매트릭스 − 유동 금융자산 ")}{wonLocal(a.reconciliation.matrix_minus_liquid_krw)}{tr(" · 매트릭스 − 은퇴자산 ")}{wonLocal(a.reconciliation.matrix_minus_retirement_krw)}</p>}<p>{tr("평가 가능한 전체 자산 ")}{wonLocal(a.matrix_total_krw)}{tr(" · 순자산 차이: 부채 ")}{wonLocal(a.debt_reserve_krw)}{tr(" 및 순자산 제외 선택. 환율 누락 ")}{a.missing_valuations.length}{tr("건.")}</p>{a.unclassified_warning && <p role="alert">{tr("분류 확인 필요 자산이 20% 이상입니다.")}</p>}<div className="table-wrap" tabIndex={0}><table aria-label={tr("자산군 × 계좌 매트릭스")}><thead><tr><th>{tr("자산군")}</th>{a.wrappers.map(w=><th key={w}>{wrappers[w]}</th>)}<th>{tr("합계")}</th></tr></thead><tbody>{Object.entries(a.matrix).map(([cls,cells])=>{const total=Object.values(cells).reduce((x,y)=>x+y,0);return <tr key={cls}><th>{classes[cls]}</th>{a.wrappers.map(w=><td key={w}>{wonLocal(cells[w]??0)} ({a.matrix_total_krw?((cells[w]??0)/a.matrix_total_krw*100).toFixed(1):'0'}%)</td>)}<td>{wonLocal(total)}</td></tr>})}<tr><th>{tr("총합")}</th>{a.wrappers.map(w=><td key={w}>{wonLocal(Object.values(a.matrix).reduce((sum,row)=>sum+(row[w]??0),0))}</td>)}<td>{wonLocal(a.matrix_total_krw)}</td></tr></tbody></table></div><details><summary>{tr("자산별 유동성·세후 계산 제한")}</summary><ul>{a.rows.map(row=><li key={row.id}>{row.id} · {row.liquidity} · {row.reasons.map(reason=>reasonLabel[reason]??reason).join(", ")||tr("유동성 제한 없음")} · {row.tax.status} · {row.tax.cost_basis_status}{tr(" · 세후 정산 엔진 미지원")}</li>)}</ul></details></>
}
const wonLocal=(value:number|null)=>value===null?tr("계산 불가"):(language()==='en'?currency(value):value.toLocaleString(localeTag())+tr("원"))
