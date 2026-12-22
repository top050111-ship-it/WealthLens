import { useSyncExternalStore } from 'react'
import { language, subscribeLocale } from './i18n'

const REPOSITORY = 'https://github.com/top050111-ship-it/WealthLens'
export const ORIGIN_MARKER = 'WL-ORIGIN-TOP050111-20261222-7F3B9C'

export default function Attribution() {
  const locale = useSyncExternalStore(subscribeLocale, language, () => 'ko' as const)
  return (
    <footer className="wealthlens-attribution" data-origin={ORIGIN_MARKER}>
      <strong>WealthLens</strong> <span>·</span> <span>© 2026</span> <span>@top050111-ship-it</span>
      <span>·</span> <a href={REPOSITORY}>{locale === 'ko' ? '원본 소스 코드' : 'Original source code'}</a>
      <span>·</span> <a href={REPOSITORY + '/blob/main/LICENSE'}>AGPL-3.0</a>
      <span>·</span> <span>{locale === 'ko' ? '보증 없이 제공됩니다' : 'Provided without warranty'}</span>
    </footer>
  )
}
