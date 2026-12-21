import {systemText} from './systemText'
import { t as tr } from './i18n'
import { useEffect, useState } from 'react'
import { api, errorMessage } from './hostedApi'
import { won } from './p1Types'
import { downloadJson } from './download'
type Preview={mapping_version:number,execution_engine_version:number,note:string,cells:{label:string,asset_class:string,initial_krw:number}[]}
type LegacyJob={id:string,state:string,failure_reason?:string,result:{paths:number,fully_funded_paths:number,distribution:{year:number,p10:number,p50:number,p90:number}[]}|null}
export default function SimulationLegacy({active}:{active:boolean}){
 const [draft,setDraft]=useState(''),[preview,setPreview]=useState<Preview>(),[job,setJob]=useState<LegacyJob>(),[error,setError]=useState(''),[busy,setBusy]=useState(false)
 function body(){const v=JSON.parse(draft);return {forecast:v.input??v.forecast??v}}
 async function run(replay=false){setBusy(true);setError('');try{if(replay)setJob(await api('/simulation/legacy-replay','POST',body()));else setPreview(await api('/simulation/legacy-preview','POST',body()))}catch(e){setError(errorMessage(e))}finally{setBusy(false)}}
 useEffect(()=>{if(!active||!job||!['queued','running'].includes(job.state))return;let live=true;const timer=setInterval(()=>{api<LegacyJob>('/forecasts/'+job.id).then(v=>{if(live)setJob(v)}).catch(e=>{if(live)setError(errorMessage(e))})},1500);return()=>{live=false;clearInterval(timer)}},[active,job?.id,job?.state])
 return <details className="panel hosted-panel"><summary>{tr("Forecast v1 호환 미리보기·원본 재생")}</summary><p>{tr("자유 이름은 custom_sleeve로 보존합니다. 원본 v1·엔진2·legacy_proportional을 사용하며 저장 원본과 과거 계산을 바꾸지 않습니다.")}</p><label>{tr("v1 시나리오 JSON")}<textarea rows={6} value={draft} onChange={e=>{setDraft(e.target.value);setPreview(undefined)}}/></label><div className="row-actions hosted-actions"><button disabled={busy||!draft} onClick={()=>void run()}>{tr("v1 매핑 미리보기")}</button><button disabled={busy||!preview} onClick={()=>void run(true)}>{tr("원본 v1 엔진으로 재생·저장")}</button></div>{error&&<p role="alert">{systemText(error)}</p>}{preview&&<><p>{systemText(preview.note)}</p>{preview.cells.map((c,i)=><p key={i}>{c.label} · {c.asset_class} · {won(c.initial_krw)}</p>)}</>}{job&&<><p role="status">v1 {job.state} {job.failure_reason}</p><button onClick={()=>downloadJson('wealthlens-legacy-replay.json',JSON.stringify(job,null,2))}>{tr("v1 재생 결과 내보내기")}</button>{job.result&&<><p>{tr("지출 충당 ")}{job.result.fully_funded_paths}/{job.result.paths}{tr("경로")}</p><div className="table-wrap"><table><thead><tr><th>{tr("연도")}</th><th>P10</th><th>P50</th><th>P90</th></tr></thead><tbody>{job.result.distribution.map(r=><tr key={r.year}><th>{r.year}</th><td>{won(r.p10)}</td><td>{won(r.p50)}</td><td>{won(r.p90)}</td></tr>)}</tbody></table></div></>}</>}</details>
}
