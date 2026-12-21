import {systemText} from './systemText'
import { t as tr } from './i18n'
import { useEffect, useRef, useState } from 'react'
import { Check, LockKeyhole, LogOut, ShieldCheck, X } from 'lucide-react'
import { decryptPlan, decryptPortfolio, encryptPlan, encryptPortfolio, openBackup, requestProfile, secureBackup, type Profile } from './vault'
import { downloadJson } from './download'
import { emptyPortfolio, totalKrw, type SavedPortfolio } from './portfolio'
import { ApiError, errorMessage } from './hostedApi'
import type { Plan } from './model'

type Page = 'loading' | 'signup' | 'signin' | 'account' | 'save' | 'open' | 'delete' | 'done' | 'retry' | 'backup'

export function Account({ plan, savedPortfolio, intent, onClose, onLoad, hosted = false, active = true, busyChanged, onSaved, onDeleted, confirmReplace }: {
  plan: Plan, savedPortfolio: SavedPortfolio, intent: 'account' | 'save', onClose: () => void, onLoad: (plan: Plan, savedPortfolio: SavedPortfolio, persisted?: boolean) => void
  hosted?: boolean
  active?: boolean, busyChanged?: (busy: boolean) => void, onSaved?: () => void, onDeleted?: () => void, confirmReplace?: () => boolean
}) {
  const hasHoldings = totalKrw(savedPortfolio.portfolio) > 0
  const dialog = useRef<HTMLDialogElement>(null)
  const [page, setPage] = useState<Page>('loading')
  const [profile, setProfile] = useState<Profile | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  function change(next: Page) {
    setError('')
    setPage(next)
  }

  function handleError(reason: unknown, loading = false) {
    if (reason instanceof Error && reason.message === 'weak') { setError(tr("흔한 암호 문구는 사용할 수 없습니다. 고유한 긴 문구를 사용하세요.")); return }
    if (reason instanceof ApiError) { if (loading) change('retry'); setError(errorMessage(reason)); return }
    if (reason instanceof Error && reason.message === 'signin') return change('signin')
    if (reason instanceof Error && reason.message === 'changed') {
      change('retry')
      setError(tr("다른 창에서 계정이나 저장한 계획이 바뀌었습니다. 다시 확인해 주세요."))
      return
    }
    change('retry')
    setError(tr("계정 서비스에 연결할 수 없습니다. 웹사이트에 로그인한 상태인지 확인해 주세요."))
  }

  async function refresh() {
    change('loading')
    try {
      const current = await requestProfile()
      setProfile(current)
      change(current ? intent : 'signup')
    } catch (reason) { handleError(reason, true) }
  }

  useEffect(() => {
    const element = dialog.current!
    if (active) { element.showModal(); void refresh() }
    else element.close()
    return () => element.close()
  }, [active])
  useEffect(() => { busyChanged?.(busy) }, [busy, busyChanged])
  useEffect(() => () => busyChanged?.(false), [busyChanged])

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    setError('')
    setBusy(true)
    const form = new FormData(event.currentTarget)
    try {
      if (page === 'signup') {
        setProfile(await requestProfile('POST', { consentVersion: 1 }))
        setNotice(tr("가입이 완료됐습니다."))
        change(intent)
      } else if (page === 'backup') {
        if (confirmReplace && !confirmReplace()) return
        const file = form.get('backup')
        if (!(file instanceof File) || !file.size) return setError(tr("암호화된 WealthLens 백업 파일을 선택하세요."))
        try {
          const restored = await openBackup(file, String(form.get('phrase')))
          onLoad(restored.plan, restored.saved ?? { portfolio: emptyPortfolio, linked: false })
        } catch {
          setError(tr("백업 파일과 암호 문구를 확인하세요."))
        }
      } else if (page === 'delete' && profile) {
        await requestProfile('DELETE', { revision: profile.revision, ...(hosted ? { password: String(form.get('accountPassword')) } : {}) })
        setProfile(null)
        if (hosted) {
          onDeleted?.()
          setNotice(tr("보관함의 저장본을 삭제했습니다. 화면의 초안은 유지했습니다."))
          change('signup')
        } else onLoadReset()
      } else if ((page === 'save' || page === 'open') && profile) {
        const phrase = String(form.get('phrase'))
        if (phrase.trim().length < 12) return setError(tr("공백을 제외하고 12자 이상의 암호 문구를 입력하세요."))
        if (profile.ciphertext) {
          let saved
          let holdings: SavedPortfolio = { portfolio: emptyPortfolio, linked: false }
          try {
            saved = await decryptPlan(profile.ciphertext, phrase)
            if (profile.portfolioCiphertext) holdings = await decryptPortfolio(profile.portfolioCiphertext, phrase)
          } catch {
            return setError(tr("잠금을 해제할 수 없습니다. 암호 문구와 계획 버전을 확인하세요."))
          }
          if (page === 'open') {
            if (confirmReplace && !confirmReplace()) return
            const latest = await requestProfile()
            if (latest?.revision !== profile.revision) return handleError(new Error('changed'))
            onLoad(saved, holdings, true)
            return
          }
        } else if (phrase !== form.get('confirm')) {
          return setError(tr("암호 문구가 일치하지 않습니다."))
        }
        const [ciphertext, portfolioCiphertext] = await Promise.all([
          encryptPlan(plan, phrase), hasHoldings ? encryptPortfolio(savedPortfolio, phrase) : null,
        ])
        setProfile(await requestProfile('PUT', { ciphertext, portfolioCiphertext, revision: profile.revision }))
        onSaved?.()
        setNotice(tr("은퇴 계획을 암호화해 저장했습니다."))
        change('done')
      }
    } catch (reason) { handleError(reason) }
    finally { setBusy(false) }
  }

  function onLoadReset() {
    window.location.reload()
  }

  const hasPlan = Boolean(profile?.ciphertext)
  const title: Record<Page, string> = {
    loading: tr("계정 확인 중"), signup: tr("WealthLens 회원가입"), signin: tr("로그인"), account: tr("내 계정"),
    save: hasPlan ? tr("저장한 계획 업데이트") : tr("계획 저장"), open: tr("계획 불러오기"),
    delete: hosted ? tr("보관함 삭제") : tr("계정 삭제"), retry: tr("계정 확인"), done: tr("저장 완료"), backup: tr("암호화한 백업 열기"),
  }
  return <dialog className="modal" ref={dialog} aria-labelledby="modalTitle"
    onCancel={e => { e.preventDefault(); if (!busy) onClose() }}>
    <div className="section-title">
      <h2 id="modalTitle">{title[page]}</h2>
      <button className="close" aria-label={tr("닫기")} disabled={busy} onClick={onClose}><X /></button>
    </div>
    <form key={page} onSubmit={submit}>
      {notice && <p className="notice"><Check size={18} />{systemText(notice)}</p>}
      {page === 'signin' && <>
        {hosted ? <p>{tr("장부 계정에 다시 로그인한 뒤 보관함을 열어 주세요.")}</p> : <>
          <p>{tr("ChatGPT로 본인을 확인한 후 개인 은퇴 계획을 저장하고 불러올 수 있습니다.")}</p>
          <a href="/signin-with-chatgpt?return_to=%2F" target="_top" className="primary">{tr("ChatGPT로 로그인")}</a>
        </>}
      </>}
      {page === 'signup' && <>
        <p>{tr("현재 로그인한 ")}{hosted ? tr("장부") : 'ChatGPT'}{tr(" 계정에 전용 WealthLens 프로필을 만듭니다.")}</p>
        <div className="privacy"><ShieldCheck />{tr("가입 시 사이트 전용 사용자 ID와 동의 버전, 변경 시각을 보관합니다. 저장한 계획은 이 기기에서 암호화되어 전송됩니다. 회원 탈퇴 시 프로필과 계획을 서비스 DB에서 삭제합니다.")}</div>
        <label className="consent"><input type="checkbox" required />{tr("계정 생성과 개인 계획 저장을 위한 정보 처리에 동의합니다.")}</label>
        <button className="primary" disabled={busy}>{tr("동의하고 가입하기")}</button>
      </>}
      {page === 'account' && <>
        <p>{hasPlan ? tr("마지막 저장 · {0}", new Date(profile!.updatedAt).toLocaleString('ko-KR')) : tr("아직 저장한 은퇴 계획이 없습니다.")}</p>
        {hasPlan && <button type="button" className="primary" onClick={() => change('open')}>{tr("저장한 계획 불러오기")}</button>}
        {profile?.ciphertext && <button type="button" className="outlined"
          onClick={() => downloadJson('wealthlens-encrypted-backup.json', secureBackup(profile))}>{tr("암호화한 백업 내려받기")}</button>}
        <button type="button" className="outlined" onClick={() => change('save')}>{tr("현재 계획 저장하기")}</button>
        {hosted && <button type="button" className="outlined" onClick={() => change('backup')}>{tr("암호화한 백업 열기")}</button>}
        {!hosted && <a className="subtle" target="_top" href="/signout-with-chatgpt?return_to=%2F"><LogOut size={16} />{tr("로그아웃")}</a>}
        <button className="danger-link" type="button" onClick={() => change('delete')}>{title.delete}</button>
      </>}
      {(page === 'save' || page === 'open') && <>
        <p><LockKeyhole size={17} /> {page === 'open' ? tr("저장한 계획으로 화면의 조건과 보유 내역을 교체합니다.") :
          hasPlan ? tr("현재 조건으로 기존 계획 하나를 덮어씁니다. 저장할 때 사용한 암호 문구를 입력하세요.") :
          tr("12자 이상의 고유한 암호 문구를 만드세요. 16자 이상 또는 관련 없는 여러 단어를 권장합니다. 다른 기기에서 불러올 때도 이 문구가 필요합니다.")}</p>
        {page === 'save' && hasHoldings && <p className="privacy">{tr("계획과 함께 종목 코드·이름·원화 평가액, 현금, 기준 시각, 계산 가정과 연결 상태를 암호화해 저장합니다. 원본 파일은 전송하지 않습니다.")}</p>}
        {page === 'save' && profile?.portfolioCiphertext && !hasHoldings &&
          <label className="consent"><input type="checkbox" required />{tr("현재 보유 내역이 비어 있어 기존에 저장한 포트폴리오도 지워집니다. 확인했습니다.")}</label>}
        <label>{tr("계획 암호 문구")}<input name="phrase" type="password" required minLength={12} maxLength={256}
          autoComplete={hasPlan ? 'current-password' : 'new-password'} /></label>
        {!hasPlan && <label>{tr("암호 문구 확인")}<input name="confirm" type="password" required maxLength={256}
          autoComplete="new-password" /></label>}
        <small>{tr("암호 문구는 서버에 전송되지 않습니다. 잊어버리면 저장한 계획을 복구할 수 없습니다.")}</small>
        <button className="primary" disabled={busy}>{busy ? tr("처리 중…") : page === 'open' ? tr("잠금 해제하고 불러오기") : hasPlan ? tr("덮어쓰기") : tr("암호화해 저장하기")}</button>
      </>}
      {page === 'delete' && <>
        <p>{hosted ? tr("은퇴 계획 보관함의 저장본을 삭제합니다.") : tr("WealthLens 프로필과 저장한 계획을 삭제하고 화면을 초기화합니다.")}{tr(" 삭제 후에는 복구할 수 없습니다.")}</p>
        <label className="consent"><input required type="checkbox" />{title.delete}{tr("를 확인합니다.")}</label>
        {hosted && <label>{tr("보관함 삭제용 계정 암호")}<input name="accountPassword" type="password" required maxLength={128} autoComplete="current-password" /></label>}
        <button disabled={busy} className="primary delete">{tr("영구 삭제하기")}</button>
      </>}
      {page === 'backup' && <>
        <p>{tr("다른 환경에서 내려받은 계획을 암호 문구로 열어 현재 화면에 불러옵니다. 이후 계획 저장을 눌러 이 계정에 복사할 수 있습니다.")}</p>
        <label>{tr("백업 파일")}<input name="backup" type="file" required accept=".json,application/json" /></label>
        <label>{tr("계획 암호 문구")}<input name="phrase" type="password" required minLength={12} maxLength={256} /></label>
        <button className="primary" disabled={busy}>{tr("백업 잠금 해제")}</button>
      </>}
      {error && <p className="error" role="alert">{systemText(error)}</p>}
      {page === 'retry' && <button className="outlined" type="button" onClick={refresh}>{tr("다시 확인하기")}</button>}
      {page === 'done' && <button type="button" className="primary" onClick={onClose}>{tr("확인")}</button>}
    </form>
  </dialog>
}
