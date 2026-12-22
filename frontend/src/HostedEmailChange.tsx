import { useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { api, errorMessage } from './hostedApi'
import { t as tr } from './i18n'
import { systemText } from './systemText'
import { useHostedStatus } from './hostedState'

export default function HostedEmailChange({ dirty, done }: { dirty: boolean, done: () => void }) {
  const [busy, setBusy] = useState(false)
  const pending = useRef(false)
  const [error, setError] = useState('')
  useHostedStatus('email-change', false, busy)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending.current || dirty) return
    const form = event.currentTarget
    const values = new FormData(form)
    form.reset()
    pending.current = true
    setBusy(true)
    setError('')
    try {
      await api('/auth/email-change', 'POST', Object.fromEntries(values))
      done()
    } catch (reason) {
      setError(errorMessage(reason))
    } finally {
      pending.current = false
      setBusy(false)
    }
  }

  return <section className="panel hosted-panel" aria-labelledby="email-change-heading">
    <h2 id="email-change-heading">{tr("로그인 이메일 변경")}</h2>
    <p>{tr("관리자에게 새 이메일 주소로 변경 코드를 보내 달라고 요청하세요. 현재 계정 암호와 받은 코드가 모두 필요합니다. 저장한 자료는 유지되며 모든 기기에서 다시 로그인해야 합니다.")}</p>
    {dirty && <p role="status">{tr("이메일을 변경하기 전에 미저장 변경 사항을 저장하세요.")}</p>}
    <form className="hosted-form" onSubmit={submit}>
      <label>{tr("받은 이메일 변경 코드")}<input name="code" required minLength={43} maxLength={43} pattern="[A-Za-z0-9_\-]{43}" autoComplete="one-time-code" /></label>
      <label>{tr("이메일 변경 확인용 계정 암호")}<input name="password" type="password" required maxLength={128} autoComplete="current-password" /></label>
      {error && <p className="error" role="alert">{systemText(error)}</p>}
      <button className="primary" disabled={busy || dirty}>{tr("이메일 변경하고 로그아웃")}</button>
    </form>
  </section>
}
