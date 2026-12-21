import {systemText} from './systemText'
import {displayDate} from './i18n'
import { localized, t as tr, localeTag } from './i18n'
const labels:Record<string,string>=localized({expense_provenance:'현재 지출 근거',amount_krw:'실제 필수지출',month:'지출 기준 월',budget_revision:'예산 리비전',holdings:'동일 식별자 합산',identity:'종목·테마',numerator_krw:'분자 금액',denominator_krw:'분모 금액',ratio:'비율',unknown_asset_ids:'식별 입력 필요 자산',warn_bps:'주의 기준(bp)',check_bps:'점검 기준(bp)',denominator:'분모 기준',note:'계산 범위·한계',months:'비상금 개월',source:'근거',min_months:'최소 개월',normal_months:'정상 개월',buckets:'버킷별 근거',bucket_id:'버킷 참조',name:'이름',volatile_krw:'변동성 자산',total_krw:'평가 소계',missing:'추가 확인 필요',window_days:'확인 기간(일)',current_krw:'현재 평가액',target_krw:'목표액',due:'기한',monthly_contribution_krw:'명시 월 적립',projected_krw:'수익률0 가정 예상액',oldest_age_days:'가장 오래된 입력 경과일',inputs:'입력별 시점',as_of:'기준일',age_days:'경과일',warn_days:'주의 일수',check_days:'점검 일수',status:'확인 상태',year:'제도 기준연도',limit_krw:'법정 한도',institution_deposit_krw:'기관명 입력별 예금 평가 소계',rule:'제도 확인 근거',official_sources:'공식 출처',official_source:'공식 출처',maturities:'예적금 만기',asset_id:'자산 참조',matures:'계약 만기',days_until:'남은 일수',contract_isa_maturities:'60일 내 ISA 계약 만기',account_id:'계좌 참조',maturity:'계약 만기',isa_transfer_days:'법정 이전 기간',credit_deadline:'세액공제 마감',foreign_equity_filing:'해외주식 신고기한'})
export default function ReviewEvidence({value,field=''}:{value:unknown,field?:string}){
 if(value===null)return <span>{tr("입력·규칙 확인 필요")}</span>
 if(Array.isArray(value))return value.length?<ul>{value.map((v,i)=><li key={i}><ReviewEvidence value={v}/></li>)}</ul>:<span>{tr("해당 입력·일정 없음")}</span>
 if(value&&typeof value==='object')return <dl>{Object.entries(value).map(([key,v])=><div key={key}><dt>{labels[key]??key}</dt><dd><ReviewEvidence value={v} field={key}/></dd></div>)}</dl>
 if(typeof value==='boolean')return <span>{value?tr("예"):tr("아니오")}</span>
 if(typeof value==='number')return <span>{field==='ratio'?(value*100).toFixed(2)+'%':value.toLocaleString(localeTag())+(field.endsWith('_krw')?tr("원"):'')}</span>
 return <span>{value==='needs_rule'?tr("공식 규칙 확인 필요"):value==='actual_complete_month'?tr("완료된 실제 월"):value==='manual_fallback'?tr("수동 입력으로 대체"):value==='manual_input'?tr("수동 입력"):['note','rule','status'].includes(field)?systemText(String(value)):['as_of','due','matures','maturity'].includes(field)?displayDate(String(value)):String(value)}</span>
}
