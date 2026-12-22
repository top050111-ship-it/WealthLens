import { useSyncExternalStore } from 'react'
import { language, subscribeLocale } from './i18n'

/** Hosted preview is an invite-only feedback environment, never a real-data workspace. */
export default function PreviewNotice() {
  const locale = useSyncExternalStore(subscribeLocale, language, language)
  return <aside className="preview-disclaimer" aria-label={locale === 'ko' ? '테스트 환경 안내' : 'Preview notice'}>
    <strong>{locale === 'ko' ? '가상 데이터 전용 테스트' : 'Synthetic-data preview only'}</strong>
    {' · '}{locale === 'ko'
      ? '실제 재무 자료·계좌번호·개인정보가 담긴 파일을 입력하거나 업로드하지 마세요.'
      : 'Do not enter or upload real financial records, account numbers, or files containing personal information.'}
  </aside>
}
