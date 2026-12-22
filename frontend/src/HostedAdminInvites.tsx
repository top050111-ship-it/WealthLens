import { useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { api, errorMessage } from './hostedApi'
import { localeTag, t as tr } from './i18n'
import { systemText } from './systemText'
import { useHostedStatus } from './hostedState'

type Invitation = { code: string, expires_at: string }

export default function HostedAdminInvites({ totpRequired = false }: { totpRequired?: boolean }) {
  const [kind, setKind] = useState<'invite' | 'email'>('invite')
  const [issued, setIssued] = useState<Invitation | null>(null)
  const [busy, setBusy] = useState(false)
  const pending = useRef(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  useHostedStatus('admin-invite', false, busy)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending.current) return
    const form = event.currentTarget
    const data = new FormData(form)
    const password = form.elements.namedItem('password') as HTMLInputElement
    password.value = ''
    const totp = form.elements.namedItem('totp') as HTMLInputElement | null
    if (totp) totp.value = ''
    pending.current = true
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const endpoint = kind === 'invite' ? '/auth/admin/invitations' : '/auth/admin/email-changes'
      const invitation = await api<Invitation>(endpoint, 'POST', Object.fromEntries(data))
      form.reset()
      setIssued(invitation)
    } catch (reason) {
      setError(errorMessage(reason))
    } finally {
      pending.current = false
      setBusy(false)
    }
  }

  return <section className="panel hosted-panel" aria-labelledby="invite-admin-heading">
    <h2 id="invite-admin-heading">{tr("관리자 · 초대 코드 발급")}</h2>
    {!issued && <div className="segmented">
      <button type="button" aria-pressed={kind === 'invite'} disabled={busy} onClick={() => { setKind('invite'); setError('') }}>{tr("초대 코드")}</button>
      <button type="button" aria-pressed={kind === 'email'} disabled={busy} onClick={() => { setKind('email'); setError('') }}>{tr("이메일 변경 코드")}</button>
    </div>}
    {kind === 'invite' ? <>
    <p>{tr("초대받을 사람의 이메일을 입력하세요. 코드는 24시간 동안 한 번만 사용할 수 있으며, 같은 이메일로 다시 발급하면 이전 코드는 무효가 됩니다.")}</p>
    <p>{tr("초대받을 사람의 이메일이 맞는지 확인하고 코드는 당사자에게만 전달하세요. 은퇴 설계 자료나 계정 암호를 함께 보내지 마세요.")}</p>
    </> : <p>{tr("기존 계정과 새 이메일을 확인하세요. 변경 코드는 30분 동안 한 번만 사용할 수 있습니다. 관리자 화면에서 이메일은 변경되지 않으며, 반드시 입력한 새 이메일 주소로만 코드를 직접 보내세요.")}</p>}
    {issued ? <>
      <p role="status">{kind === 'invite' ? tr("초대 코드를 발급했습니다. 화면을 닫거나 이동하면 다시 표시할 수 없습니다.") : tr("이메일 변경 코드를 발급했습니다. 화면을 닫거나 이동하면 다시 표시할 수 없습니다.")}</p>
      <p>{tr("만료 시각")}: {new Intl.DateTimeFormat(localeTag(), { year:'numeric', month:'short', day:'numeric', hour:'2-digit', minute:'2-digit', timeZone:'Asia/Seoul', timeZoneName:'short' }).format(new Date(issued.expires_at))}</p>
      <label className="hosted-form">{kind === 'invite' ? tr("발급한 초대 코드") : tr("발급한 이메일 변경 코드")}<input value={issued.code} readOnly autoComplete="off" spellCheck={false} /></label>
      <button type="button" onClick={async () => {
        try { await navigator.clipboard.writeText(issued.code); setNotice(kind === 'invite' ? tr("초대 코드를 복사했습니다.") : tr("이메일 변경 코드를 복사했습니다.")) }
        catch { setNotice(tr("자동으로 복사할 수 없습니다. 표시된 코드를 선택해 직접 복사하세요.")) }
      }}>{kind === 'invite' ? tr("초대 코드 복사") : tr("이메일 변경 코드 복사")}</button>
      <button type="button" onClick={() => { setIssued(null); setNotice('') }}>{tr("코드 닫기")}</button>
      {notice && <p role="status">{notice}</p>}
    </> : <form className="hosted-form" key={kind} onSubmit={submit}>
      {kind === 'invite' ? <label>{tr("초대받을 이메일")}<input name="email" type="email" required maxLength={254} autoComplete="off" /></label> : <>
        <label>{tr("기존 로그인 이메일")}<input name="current_email" type="email" required maxLength={254} autoComplete="off" /></label>
        <label>{tr("새 로그인 이메일")}<input name="new_email" type="email" required maxLength={254} autoComplete="off" /></label>
      </>}
      <label>{tr("관리자 계정 암호")}<input name="password" type="password" required maxLength={128} autoComplete="current-password" /></label>
      {totpRequired && <label>{tr("관리자 인증 앱 코드")}<input name="totp" type="text" inputMode="numeric" pattern="[0-9]{6}" required autoComplete="one-time-code" minLength={6} maxLength={6} /></label>}
      {error && <p className="error" role="alert">{systemText(error)}</p>}
      <button className="primary" disabled={busy}>{kind === 'invite' ? tr("초대 코드 발급") : tr("이메일 변경 코드 발급")}</button>
    </form>}
  </section>
}
