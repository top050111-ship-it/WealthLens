import {systemText} from './systemText'
import { t as tr } from './i18n'
import { useEffect, useRef, useState } from 'react'
import { errorMessage } from './hostedApi'
import { useHostedStatus } from './hostedState'

export default function ReauthDialog({ active, close, submit, title = tr("장부 파일 내보내기 재인증"), description = tr("현재 화면의 미저장 장부 초안을 포함한 평문 JSON입니다. 편집 폼은 먼저 초안에 반영하세요. 내려받은 파일을 안전하게 보관하세요."), action = tr("재인증하고 내려받기") }: { active: boolean, close: () => void, submit: (password: string) => Promise<void>, title?: string, description?: string, action?: string }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useHostedStatus('export', false, busy)
  useEffect(() => {
    const element = dialog.current!
    if (active) element.showModal()
    else { element.close(); setPassword('') }
    return () => element.close()
  }, [active])
  return <dialog ref={dialog} className="modal" aria-labelledby="export-title" onCancel={event => { event.preventDefault(); if (!busy) close() }}>
    <h2 id="export-title">{title}</h2>
    <p>{description}</p>
    <form onSubmit={async event => {
      event.preventDefault(); if (busy) return
      setBusy(true); setError('')
      try { await submit(password); close() } catch (reason) { setError(errorMessage(reason)) }
      finally { setPassword(''); setBusy(false) }
    }}>
      <label>{tr("장부 계정 암호")}<input type="password" required maxLength={128} autoComplete="current-password" value={password} onChange={event => setPassword(event.target.value)} /></label>
      {error && <p role="alert" className="error">{systemText(error)}</p>}
      <button className="primary" disabled={busy}>{action}</button>
      <button type="button" disabled={busy} onClick={close}>{tr("취소")}</button>
    </form>
  </dialog>
}
