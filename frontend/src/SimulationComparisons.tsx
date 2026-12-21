import {systemText} from './systemText'
import { localized, t as tr } from './i18n'
import { useEffect, useRef, useState } from 'react'
import { api, ApiError, errorMessage } from './hostedApi'
import { won } from './p1Types'
import type { Distribution } from './SimulationInsights'
type Result={goal_reached_paths?:number|null,paths:number,fully_funded_paths:number,distribution:Distribution[]}
type Job={id:string,state:string,result:Result|null,failure_reason?:string|null}
type Change={label:string,change:string,value?:number}
type Row={label:string,job?:Job,error?:string}
const longevity:Change[]=localized([90,95,100].map(value=>({label:value+'세 종료',change:'end_age',value})))
const sensitivity:Change[]=localized([{label:'수익률 +1%p',change:'return',value:100},{label:'수익률 −1%p',change:'return',value:-100},{label:'적립 +10만원',change:'saving',value:100000},{label:'적립 −10만원',change:'saving',value:-100000},{label:'물가 +0.5%p',change:'inflation',value:50},{label:'물가 −0.5%p',change:'inflation',value:-50},{label:'국민연금 개시 +1세',change:'national_start',value:1},{label:'국민연금 개시 −1세',change:'national_start',value:-1},{label:'국민연금 금액 −10%',change:'national_benefit',value:-1000}])
const stress:Change[]=localized([{label:'선택지출 가드레일 끄기',change:'guardrail',value:0},{label:'선택지출 가드레일 켜기',change:'guardrail',value:1},{label:'Student-t 충격',change:'student_t'},{label:'위기 상관',change:'crisis_correlation'}])
export default function SimulationComparisons({base,active,onRefresh}:{base:Job,active:boolean,onRefresh:()=>Promise<void>}){
 const [rows,setRows]=useState<Row[]>([]),[running,setRunning]=useState(false),[notice,setNotice]=useState('')
 const batch=useRef<{queue:Change[],index:number,current?:Job,started:number,base:string}>({queue:[],index:0,started:0,base:base.id})
 const flight=useRef(false),refresh=useRef(onRefresh);refresh.current=onRefresh
 useEffect(()=>{setRows([]);setRunning(false);setNotice('');batch.current={queue:[],index:0,started:0,base:base.id}},[base.id])
 useEffect(()=>{if(!active||!running)return;let live=true
  async function updateList(){try{await refresh.current()}catch(e){if(live){setNotice(tr("저장 목록 조회 실패: ")+errorMessage(e));if(e instanceof ApiError&&[401,403,429].includes(e.status))setRunning(false)}}}
  async function tick(){if(flight.current||!live)return;flight.current=true;const b=batch.current
   try{if(b.base!==base.id)return
    if(b.index>=b.queue.length){setRunning(false);await updateList();return}
    const change=b.queue[b.index]
    if(!b.current){const next=await api<Job>('/simulation/jobs/'+b.base+'/variant','POST',{change:change.change,value:change.value??0});b.current=next;b.started=Date.now()}
    else if(['queued','running'].includes(b.current.state)){b.current=await api<Job>('/forecasts/'+b.current.id)}
    if(!live||batch.current!==b)return
    const current=b.current,index=b.index;setRows(old=>old.map((row,i)=>i===index?{...row,job:current}:row))
    if(!['queued','running'].includes(current.state)){b.index++;b.current=undefined;await updateList()}
    else if(Date.now()-b.started>180000){setNotice(tr("계산 대기가 길어 비교를 멈췄습니다. 저장 목록에서 상태를 확인하세요."));setRunning(false)}
   }catch(e){if(!live||batch.current!==b)return;const index=b.index;setRows(old=>old.map((row,i)=>i===index?{...row,error:errorMessage(e)}:row));b.index++;b.current=undefined;if(e instanceof ApiError&&[401,403,429].includes(e.status)){setNotice(tr("인증 또는 요청 한도로 중단했습니다. 완료한 결과는 보존됩니다."));setRunning(false)}}finally{flight.current=false}}
  const timer=setInterval(()=>void tick(),1500);void tick();return()=>{live=false;clearInterval(timer)}
 },[active,running,base.id])
 function start(queue:Change[]){batch.current={queue,index:0,started:0,base:base.id};setRows(queue.map(c=>({label:c.label})));setNotice('');setRunning(true)}
 const original=base.result
 return <section><h3>{tr("장수·민감도·스트레스 비교")}</h3><p>{tr("기준 시나리오는 유지하고 변수 하나를 바꾼 복사본을 순서대로 저장합니다. 확률과 중앙값의 차이만 표시하며 우열을 판정하지 않습니다. 입력이 없는 적립·국민연금 조건은 오류 이유를 표시합니다. 국민연금 개시 비교는 입력 조회 월액을 유지한 일정 비교이며 조기·연기 증액은 재산정하지 않습니다. 정상개시 기준액(normal_start)은 금액까지 달라지므로 일정 비교를 거절하며, 선택 개시 시점 조회 월액이 필요합니다.")}</p><div className="row-actions hosted-actions"><button disabled={running||!original} onClick={()=>start(longevity)}>{tr("90·95·100세 비교")}</button><button disabled={running||!original} onClick={()=>start(sensitivity)}>{tr("민감도 9조건 비교")}</button><button disabled={running||!original} onClick={()=>start(stress)}>{tr("가드레일·스트레스 4조건 비교")}</button><button disabled={running} onClick={()=>start([{label:tr("동일 조건 복제"),change:'clone'}])}>{tr("동일 조건 저장 복제")}</button>{running&&<button onClick={()=>{setRunning(false);setNotice(tr("비교 생성을 멈췄습니다. 이미 제출한 계산은 저장 목록에 남습니다."))}}>{tr("비교 생성 중지")}</button>}</div>{running&&<p role="status">{active?tr("비교 계산 진행 중"):tr("다른 탭을 보는 동안 다음 비교 생성·조회가 일시 정지됩니다.")}</p>}{notice&&<p role="status">{systemText(notice)}</p>}{rows.length>0&&<div className="table-wrap"><table aria-label={tr("시나리오 민감도 비교")}><thead><tr><th>{tr("변경 조건")}</th><th>{tr("상태")}</th><th>{tr("지출 충당 확률·차이")}</th><th>{tr("잔여 목표 포함 달성 확률·차이")}</th><th>{tr("공통 시점")}</th><th>{tr("실질 지출 가능 P50·차이")}</th><th>{tr("각 종료 개월")}</th></tr></thead><tbody>{rows.map((row,i)=>{const r=row.job?.result;const common=r?.distribution.filter(p=>original?.distribution.some(v=>v.month===p.month)).at(-1);const old=original?.distribution.find(v=>v.month===common?.month);const probability=r?r.fully_funded_paths/r.paths*100:null;const delta=probability!==null&&original?probability-original.fully_funded_paths/original.paths*100:null;const goal=typeof r?.goal_reached_paths==='number'?r.goal_reached_paths/r.paths*100:null;const baseGoal=typeof original?.goal_reached_paths==='number'?original.goal_reached_paths/original.paths*100:null;return <tr key={i}><th>{systemText(row.label)}</th><td>{row.error??row.job?.failure_reason??row.job?.state??tr("대기")}</td><td>{probability===null?tr("계산 전"):probability.toFixed(1)+'% / '+delta!.toFixed(1)+'%p'}</td><td>{goal!==null&&baseGoal!==null?goal.toFixed(1)+'% / '+(goal-baseGoal).toFixed(1)+'%p':tr("목표 금액 확인 필요")}</td><td>{common?.month??'—'}{tr("개월")}</td><td>{common&&old?won(common.spendable_real.p50)+' / '+won(common.spendable_real.p50-old.spendable_real.p50):'—'}</td><td>{r?.distribution.at(-1)?.month??'—'}</td></tr>})}</tbody></table></div>}<p>{tr("확률은 각 조건의 종료 기간까지의 결과입니다. 금액 차이는 양쪽에 실제 관측된 마지막 공통 시점에서 계산하며 보간하지 않습니다. Student-t는 분산 정규화·절단한 별도 스트레스이며 기본 로그정규와 평균이 같다고 가정하지 않습니다.")}</p></section>
}
