import {systemText} from './systemText'
import { t as tr, localeTag } from './i18n'
import { useEffect, useRef, useState } from 'react'
import { api, errorMessage } from './hostedApi'
import { notifySessionChanged, sessionExpired, useHostedStatus } from './hostedState'

type Session = { id: string, created_at: string, expires_at: string, current: boolean }
export default function HostedSessions({ active }: { active: boolean }) {
  const [sessions, setSessions] = useState<Session[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [password, setPassword] = useState('')
  const [nextPassword, setNextPassword] = useState('')
  const foreground = useRef(active)
  foreground.current = active
  useHostedStatus('sessions', false, busy)
  async function read() {
    if (!foreground.current) return
    try { const next = await api<Session[]>('/auth/sessions'); if (foreground.current) setSessions(next) }
    catch (reason) { if (foreground.current) setError(errorMessage(reason)) }
  }
  useEffect(() => { if (active) void read(); else { setPassword(''); setNextPassword('') } }, [active])
  async function revoke(session: Session) {
    setBusy(true); setError('')
    try { await api('/auth/sessions/' + session.id, 'DELETE'); if (session.current) { notifySessionChanged(); sessionExpired() } else await read() }
    catch (reason) { setError(errorMessage(reason)) }
    finally { setBusy(false) }
  }
  return <section className="panel hosted-panel">
    <h2>{tr("로그인 세션")}</h2>
    <button className="outlined" disabled={busy} onClick={read}>{tr("세션 다시 조회")}</button>
    <ul className="hosted-records">{sessions.map(session => <li key={session.id}>
      <span>{session.current ? tr("현재 기기") : tr("다른 로그인")}{tr(" · 생성 ")}{new Date(session.created_at).toLocaleString(localeTag())}{tr(" · 만료 ")}{new Date(session.expires_at).toLocaleString(localeTag())}</span>
      <button disabled={busy} onClick={() => revoke(session)}>{session.current ? tr("현재 세션 종료") : tr("세션 종료")}</button>
    </li>)}</ul>
    <h2>{tr("계정 암호 변경")}</h2>
    <p>{tr("변경하면 현재 기기를 포함한 모든 세션이 종료됩니다. 이 창의 초안은 보존하며 새 암호로 다시 로그인해야 합니다.")}</p>
    <form className="hosted-form" onSubmit={async event => {
      event.preventDefault(); if (busy) return
      setBusy(true); setError('')
      try { await api('/auth/password', 'POST', { password, new_password: nextPassword }); sessionExpired() }
      catch (reason) { setError(errorMessage(reason)) }
      finally { setPassword(''); setNextPassword(''); setBusy(false) }
    }}>
      <label>{tr("현재 계정 암호")}<input type="password" autoComplete="current-password" required value={password} onChange={event => setPassword(event.target.value)} /></label>
      <label>{tr("새 계정 암호")}<input type="password" autoComplete="new-password" minLength={12} maxLength={128} required value={nextPassword} onChange={event => setNextPassword(event.target.value)} /></label>
      <button disabled={busy} className="primary">{tr("암호 변경하고 모든 세션 종료")}</button>
    </form>
    {error && <p role="alert" className="error">{systemText(error)}</p>}
  </section>
}
