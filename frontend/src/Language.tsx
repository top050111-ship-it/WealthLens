import {useSyncExternalStore,type ReactNode} from 'react'
import {language,setLanguage,subscribeLocale} from './i18n'
export default function Language({children}:{children:()=>ReactNode}){
 const locale=useSyncExternalStore(subscribeLocale,language,()=> 'ko' as const)
 return <div lang={locale}><div className="language-control"><label>{locale==='ko'?'언어':'Language'} <select aria-label="Language / 언어" value={locale} onChange={e=>setLanguage(e.target.value==='en'?'en':'ko')}><option value="ko">한국어</option><option value="en">English</option></select></label></div>{children()}</div>
}
