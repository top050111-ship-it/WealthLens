import {displayDate} from './i18n'
import {systemText} from './systemText'
import { t as tr } from './i18n'
import { useState } from 'react'
import { api, errorMessage } from './hostedApi'
import { downloadJson } from './download'
import { useHostedStatus } from './hostedState'
import ReauthDialog from './ReauthDialog'

type History = {
  current: { revision: string, supported: boolean, readable: boolean } | null
  entries: { revision: string, saved_at: string, archived_at: string, document_hash: string, schema_valid: boolean,schema_version?:number,item_counts?:Record<string,number|null>,count_changes?:Record<string,number|null>|null }[]
  pruned_count?:number, pruned_at?:string|null, max_entries: number, retention_days: number
}
export default function WorkspaceRecovery({ active, busy: parentBusy, beforeRestore, restored }: {
  active: boolean, busy: boolean, beforeRestore: () => boolean, restored: () => Promise<void>
}) {
  const [history, setHistory] = useState<History>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [action, setAction] = useState<{ kind: 'raw' | 'restore', revision: string }>()
  useHostedStatus('recovery', false, busy)
  async function load() {
    setBusy(true); setError('')
    try { setHistory(await api<History>('/workspace/history')) }
    catch (reason) { setError(errorMessage(reason)) }
    finally { setBusy(false) }
  }
  return <section className="panel hosted-panel" aria-label={tr("서버 장부 복구")}>
    <h2>{tr("서버 장부 복구")}</h2>
    <button disabled={busy || parentBusy} onClick={load}>{tr("서버 복구 기록 확인")}</button>
    {error && <p role="alert" className="error">{systemText(error)}</p>}
    {history && <fieldset disabled={busy || parentBusy}>
      <p>{tr("덮어쓰기 전 원본을 최대 ")}{history.max_entries}{tr("개, ")}{history.retention_days}{tr("일 보존합니다. 복원은 새 리비전을 만들며 기존 저널은 보존합니다. 원본 파일은 평문 JSON이므로 안전하게 보관하세요.")}</p>
      {Boolean(history.pruned_count)&&<p role="status">{tr("보존 정책에 따라 이전 기록 ")}{history.pruned_count}{tr("개가 정리됐습니다. 마지막 정리 ")}{history.pruned_at}.</p>}
      {history.current && <>
        {!history.current.supported && <p role="alert">{tr("지원하지 않는 장부 버전입니다. 호환 버전을 확인할 때까지 저장·복원이 차단됩니다.")}</p>}
        <button onClick={() => setAction({ kind: 'raw', revision: history.current!.revision })}>{tr("현재 저장 원본 내려받기")}</button>
      </>}
      {!history.entries.length && <p>{tr("보존된 이전 기록이 없습니다.")}</p>}
      <ul>{history.entries.map(entry => <li key={entry.revision}>
        <p>{displayDate(entry.saved_at)}{tr(" · 리비전 ")}{entry.revision}{!entry.schema_valid && tr(" · 형식 확인 필요")}{tr(" · 스키마 ")}{entry.schema_version??tr("미확인")}{tr(" · 원본 해시 ")}{entry.document_hash}</p><p>{tr("항목 수 ")}{JSON.stringify(entry.item_counts??{})}{tr(" · 직전 보존본 대비 ")}{entry.count_changes?JSON.stringify(entry.count_changes):tr("비교 원본 없음")}</p>
        <button onClick={() => setAction({ kind: 'raw', revision: entry.revision })}>{tr("이전 원본 내려받기")}</button>
        <button disabled={!history.current?.supported} onClick={() => {
          if (beforeRestore() && window.confirm(tr("선택한 기록으로 서버 장부를 되돌릴까요? 새 리비전을 만들고 현재본은 보존합니다."))) setAction({ kind: 'restore', revision: entry.revision })
        }}>{tr("이 기록으로 복원")}</button>
      </li>)}</ul>
    </fieldset>}
    {action && <ReauthDialog active={active} close={() => setAction(undefined)}
      title={action.kind === 'raw' ? tr("저장 원본 다운로드 재인증") : tr("서버 장부 복원 재인증")}
      description={action.kind === 'raw' ? tr("변환 전 저장 원본과 리비전을 평문 JSON으로 내려받습니다. 파일을 안전하게 보관하세요.") : tr("선택한 이전 기록으로 장부를 복원합니다. 현재 서버 원본을 보존하고 기존 저널을 병합합니다. 화면의 미저장 입력은 교체됩니다.")}
      action={action.kind === 'raw' ? tr("재인증하고 내려받기") : tr("재인증하고 복원")}
      submit={async password => {
        setBusy(true)
        try {
          if (action.kind === 'raw') {
            const value = await api<{ revision: string, workspace: object }>('/workspace/raw', 'POST', { password, revision: action.revision })
            downloadJson(`wealthlens-original-${value.revision}.json`, JSON.stringify(value.workspace))
          } else {
            await api('/workspace/restore', 'POST', { password, revision: history!.current!.revision, source_revision: action.revision })
            await restored()
            await load()
          }
        } finally { setBusy(false) }
      }} />}
  </section>
}
