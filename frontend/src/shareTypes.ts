import { localized } from './i18n'
export type SharePayload={as_of:string,valuation_status:'complete'|'partial',dashboard?:{basis:string,known_assets_krw?:number,total_debt_krw?:number,net_worth_krw?:number|null,allocation:{asset_class:string,share:number|null,amount_krw?:number}[]},buckets?:{label:string,progress:number|null,current_krw?:number,target_krw?:number,due?:string}[],review?:{key:string,title:string,level:string,status:string}[]}
export type SharedResult={id:string,mode:'snapshot'|'live',scopes:string[],hide_amounts:boolean,generated_at:string,expires_at:string,payload:SharePayload,notice:string}
export type ShareEntry={id:string,mode:'snapshot'|'live',scopes:string[],hide_amounts:boolean,created_at:string,expires_at:string,revoked_at:string|null,recipients:string[]}
export type SharePreview={payload:SharePayload,digest:string,mode:'snapshot'|'live',hide_amounts:boolean,recipients:string[],expires_at:string,notice:string}
export type AuditEvent={id:string,kind:string,outcome:string,share_id:string|null,created_at:string}
export const scopeLabels:Record<string,string>=localized({dashboard:'대시보드',buckets:'버킷',review:'점검'})
export const auditLabels:Record<string,string>=localized({login:'로그인',share_create:'공유 생성',share_revoke:'공유 폐기',share_expiry:'공유 만료 변경',share_access:'공유 접근',data_export:'데이터 내보내기',account_delete:'계정 삭제'})
