import en from './locales/en.json'
export type Locale='ko'|'en'
let current:Locale='ko'
const listeners=new Set<()=>void>()
export const language=()=>current
export const localeTag=()=>current==='ko'?'ko-KR':'en-US'
export function setLanguage(value:Locale){if(value===current)return;current=value;if(typeof document!=='undefined')document.documentElement.lang=value;listeners.forEach(fn=>fn())}
export function subscribeLocale(fn:()=>void){listeners.add(fn);return()=>{listeners.delete(fn)}}
export function t(source:string,...args:unknown[]):string{const value=current==='en'?(en as Record<string,string>)[source]??source:source;return args.length?value.replace(/\{(\d+)\}/g,(_,i)=>String(args[Number(i)]??'')):value}
/** Only declared UI label maps are wrapped. Never wrap financial documents or user fields. */
export function localized<T extends object>(source:T):T{return new Proxy(source,{get(target,key,receiver){const value=Reflect.get(target,key,receiver);if(typeof value==='string')return t(value);if(value!==null&&typeof value==='object')return localized(value);return value}})}
export function currency(value:number,currency='KRW'){return new Intl.NumberFormat(localeTag(),{style:'currency',currency,currencyDisplay:'code',minimumFractionDigits:currency==='KRW'?0:2,maximumFractionDigits:currency==='KRW'?0:2}).format(value)}
export function displayDate(value:string|null|undefined){if(value==null)return '—';if(current==='ko')return value;const d=new Date(value.length===10?value+'T00:00:00Z':value);if(!Number.isFinite(d.getTime()))return value;return new Intl.DateTimeFormat(localeTag(),{dateStyle:'medium',...(value.length===10?{}:{timeStyle:'short' as const}),timeZone:value.length===10?'UTC':'Asia/Seoul'}).format(d)+(value.length===10?'':' (Asia/Seoul)')}
