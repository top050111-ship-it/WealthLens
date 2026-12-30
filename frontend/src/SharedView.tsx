import {systemText} from './systemText'
import { t as tr, localeTag } from './i18n'
import {useEffect,useState} from 'react'
import {api,errorMessage,ApiError} from './hostedApi'
import {sessionExpiredEvent,sessionStarted,watchSessionChanges} from './hostedState'
import ShareContent,{TermsDraft} from './ShareContent'
import type {SharedResult} from './shareTypes'
export default function SharedView(){
 const [token]=useState(()=>window.location.hash.slice(1)),[authenticated,setAuthenticated]=useState(false),[checking,setChecking]=useState(true),[busy,setBusy]=useState(false),[error,setError]=useState(''),[result,setResult]=useState<SharedResult>()
 useEffect(()=>{
  window.history.replaceState(null,'','/shared');document.title=tr("WealthLens · 읽기 전용 공유")
  let current=true
  const expire=()=>{setAuthenticated(false);setResult(undefined)}
  window.addEventListener(sessionExpiredEvent,expire)
  const stop=watchSessionChanges()
  void api<{owner_id:string}>('/auth/session').then(session=>{if(current){sessionStarted(session.owner_id);setAuthenticated(true)}}).catch(()=>{}).finally(()=>{if(current)setChecking(false)})
  return()=>{current=false;window.removeEventListener(sessionExpiredEvent,expire);stop()}
 },[])
 async function perform(work:()=>Promise<void>){if(busy)return;setBusy(true);setError('');try{await work()}catch(e){if(e instanceof ApiError&&e.status===401){setAuthenticated(false);setResult(undefined)}setError(errorMessage(e))}finally{setBusy(false)}}
 return <main className="shell hosted-shell p1-panel"><h1>{tr("읽기 전용 공유")}</h1><p>{tr("소유자가 선택한 활성 초대 계정만 열 수 있습니다. 일반 정보이며 개인 재무 자문·수익 보장이 아닙니다.")}</p>{error&&<p role="alert">{systemText(error)}</p>}{!token?<p role="status">{tr("원본 공유 링크를 다시 여세요. 비밀 토큰은 이 화면의 메모리에만 보관하며 새로고침하면 사라집니다.")}</p>:checking?<p role="status">{tr("로그인 상태 확인 중.")}</p>:!authenticated?<section className="panel hosted-panel"><h2>{tr("기존 초대 계정 로그인")}</h2><form className="hosted-form" onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);const email=String(f.get('email')),password=String(f.get('password'));e.currentTarget.reset();void perform(async()=>{const login=await api<{owner_id:string}>('/auth/login','POST',{email,password});const session=await api<{owner_id:string}>('/auth/session','GET',undefined,login.owner_id);if(session.owner_id!==login.owner_id)throw new ApiError(401,"로그인이 필요합니다.");sessionStarted(session.owner_id);setAuthenticated(true)})}}><label>{tr("공유 수신 계정 이메일")}<input type="email" name="email" required autoComplete="username" maxLength={320}/></label><label>{tr("공유 수신 계정 암호")}<input name="password" type="password" required autoComplete="current-password" maxLength={128}/></label><button disabled={busy}>{tr("초대 계정으로 로그인")}</button></form></section>:<button disabled={busy} onClick={()=>void perform(async()=>{setResult(undefined);setResult(await api('/shares/open','POST',{token}))})}>{tr("선택 공유 내용 열기")}</button>}{result&&<><p role="status">{result.mode==='snapshot'?tr("생성 시점 스냅샷"):tr("실시간 원본 조회")} · {new Date(result.generated_at).toLocaleString(localeTag())}{tr(" · 링크 만료 ")}{new Date(result.expires_at).toLocaleString(localeTag())}</p><p>{systemText(result.notice)}</p><ShareContent payload={result.payload} hide={result.hide_amounts}/></>}<TermsDraft/></main>
}
