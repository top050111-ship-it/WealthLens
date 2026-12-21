import { t as tr } from './i18n'
import type {DemoProfile} from './demoProfile'
const moneyLimit=100_000_000_000
const safe=(v:number)=>{if(!Number.isSafeInteger(v)||v<0)throw Error(tr("합성 계산의 정확한 정수 상한을 확인하세요."));return v}
export function validateDemo(p:DemoProfile){
 const money=[p.debt_krw,p.public_monthly_krw,p.spouse_public_monthly_krw,p.private_monthly_krw,p.post_work_monthly_krw,p.current_income_monthly_krw,p.current_spending_monthly_krw,p.current_essential_monthly_krw,p.retirement_spending_monthly_krw,p.health_extra_monthly_krw,p.care_once_krw,p.monthly_saving_krw,p.legacy_goal_krw,...p.assets.flatMap(a=>[a.value_krw,...(a.cost_basis_krw===null?[]:[a.cost_basis_krw])]),...p.buckets.flatMap(b=>[b.target_krw,b.monthly_krw])]
 if(money.some(v=>!Number.isSafeInteger(v)||v<0||v>moneyLimit))throw Error(tr("합성 금액은0~1000억원의 정수여야 합니다."))
 if(!/^\d{4}-\d{2}-\d{2}$/.test(p.as_of)||!Number.isFinite(Date.parse(p.as_of)))throw Error(tr("합성 기준일을 확인하세요."))
 if(p.assets.length>20||p.buckets.length>100||p.journal.length>500||p.assets.some(a=>!['cash','global_equity','kr_bond','real_estate_primary'].includes(a.asset_class)||!['general','pension'].includes(a.wrapper)||!a.name.trim()||a.name.length>120)||p.buckets.some(b=>!b.name.trim()||b.name.length>120||!Number.isFinite(Date.parse(b.due)))||p.journal.some(j=>!p.assets.some(a=>a.id===j.asset_id)||!j.title.trim()||j.title.length>120||!j.hypothesis.trim()||j.hypothesis.length>2000||!j.revisit_condition.trim()||j.revisit_condition.length>2000||!Number.isInteger(j.version)||j.version<1||j.version>200))throw Error(tr("합성 이름·참조·기록 한도를 확인하세요."))
 const year=Number(p.as_of.slice(0,4)),age=year-p.birth_year,spouseAge=year-p.spouse_birth_year
 if(!Number.isInteger(p.birth_year)||p.birth_year<1940||p.birth_year>2006||!Number.isInteger(p.spouse_birth_year)||p.spouse_birth_year<1940||p.spouse_birth_year>2006||p.retirement_age<age||p.retirement_age>80||p.end_age<=age||p.end_age>110||p.spouse_end_age<=spouseAge||p.spouse_end_age>110||[p.retirement_age,p.end_age,p.spouse_end_age,p.public_start_age,p.spouse_public_start_age,p.private_start_age,p.private_end_age,p.post_work_end_age,p.care_age,p.nominal_return_bps,p.inflation_bps].some(v=>!Number.isInteger(v)))throw Error(tr("현재 나이·은퇴/종료 나이 범위를 확인하세요."))
 if([p.public_start_age,p.spouse_public_start_age,p.private_start_age].some(a=>a<0||a>110)||p.private_end_age<=p.private_start_age||p.private_end_age>110||p.post_work_end_age<age||p.post_work_end_age>110||p.care_age<age||p.care_age>110)throw Error(tr("합성 수령·근로·간병 나이 구간을 확인하세요."))
 if(p.nominal_return_bps < -1000||p.nominal_return_bps>1000||p.inflation_bps<0||p.inflation_bps>1000)throw Error(tr("합성 연 수익률은−10~10%, 물가는0~10% 범위입니다."))
 if(p.current_essential_monthly_krw>p.current_spending_monthly_krw)throw Error(tr("현재 필수지출은 현재 총지출 이하여야 합니다."))
 if(new Set(p.assets.map(a=>a.id)).size!==p.assets.length||new Set(p.buckets.map(b=>b.id)).size!==p.buckets.length||p.assets.some(a=>a.bucket_id&&!p.buckets.some(b=>b.id===a.bucket_id)))throw Error(tr("합성 자산·버킷 참조를 확인하세요."))
 return p
}
export type DemoYear={year:number,age:number,spouse_age:number|null,retired:boolean,bridge:boolean,work_krw:number,public_krw:number,spouse_public_krw:number,private_krw:number,income_krw:number,spending_krw:number,care_krw:number,withdrawal_krw:number,shortfall_krw:number,spendable_krw:number,pension_remaining_krw:number,debt_remaining_krw:number,net_worth_krw:number,nominal_factor:number}
export function calculateDemo(input:DemoProfile){
 const p=validateDemo(input),year=Number(p.as_of.slice(0,4)),age=year-p.birth_year
 const financial=p.assets.filter(a=>a.wrapper==='general'&&a.asset_class!=='real_estate_primary').reduce((n,a)=>n+a.value_krw,0)
 const home=p.assets.filter(a=>a.asset_class==='real_estate_primary').reduce((n,a)=>n+a.value_krw,0)
 let pension=p.assets.filter(a=>a.wrapper==='pension'&&a.asset_class!=='real_estate_primary').reduce((n,a)=>n+a.value_krw,0),spendable=financial,debt=p.debt_krw,reserved=false
 const initialPension=pension,rate=(1+p.nominal_return_bps/10000)/(1+p.inflation_bps/10000)-1
 const end=Math.max(p.birth_year+p.end_age,p.spouse_enabled?p.spouse_birth_year+p.spouse_end_age:0),rows:DemoYear[]=[]
 for(let y=year+1;y<=end;y++){
  const a=y-p.birth_year,sa=y-p.spouse_birth_year,selfAlive=a<=p.end_age,spouseAlive=p.spouse_enabled&&sa<=p.spouse_end_age,retired=a>=p.retirement_age
  if(y>year)spendable=safe(Math.round(spendable*(1+rate)))
  if(retired&&!reserved){const payment=Math.min(debt,spendable);spendable-=payment;debt-=payment;reserved=true}
  const publicIncome=selfAlive&&a>=p.public_start_age?p.public_monthly_krw*12:0,spousePublic=spouseAlive&&sa>=p.spouse_public_start_age?p.spouse_public_monthly_krw*12:0
  const privateIncome=selfAlive&&a>=p.private_start_age&&a<p.private_end_age?Math.min(pension,p.private_monthly_krw*12):0
  pension=safe(pension-privateIncome)
  const work=selfAlive?(!retired?p.current_income_monthly_krw*12:a<p.post_work_end_age?p.post_work_monthly_krw*12:0):0
  const income=safe(work+publicIncome+spousePublic+privateIncome),scale=p.spouse_enabled?(selfAlive&&spouseAlive?1:selfAlive||spouseAlive?0.7:0):(selfAlive?1:0)
  const spending=safe(Math.round((retired?p.retirement_spending_monthly_krw:p.current_spending_monthly_krw)*12*scale)+(a>=80&&(selfAlive||spouseAlive)?p.health_extra_monthly_krw*12:0)),care=selfAlive&&a===p.care_age?p.care_once_krw:0,needed=Math.max(0,spending+care-income)
  const withdrawal=Math.min(spendable,needed),shortfall=safe(needed-withdrawal)
  spendable=safe(spendable-withdrawal)
  if(needed===0){const surplus=income-spending-care;spendable=safe(spendable+(retired?surplus:Math.min(surplus,p.monthly_saving_krw*12)))}
  const net=spendable+pension+home-debt
  if(!Number.isSafeInteger(net))throw Error(tr("합성 순자산 정수 상한을 확인하세요."))
  const nominalFactor=(1+p.inflation_bps/10000)**(y-year)
  if([net,spendable,pension,debt,income,spending+care,shortfall].some(v=>!Number.isSafeInteger(Math.round(v*nominalFactor))))throw Error(tr("합성 명목 계산의 정확한 정수 상한을 확인하세요."))
  rows.push({year:y,age:a,spouse_age:p.spouse_enabled?sa:null,retired,bridge:retired&&((selfAlive&&a<p.public_start_age)||(spouseAlive&&sa<p.spouse_public_start_age)),work_krw:work,public_krw:publicIncome,spouse_public_krw:spousePublic,private_krw:privateIncome,income_krw:income,spending_krw:spending,care_krw:care,withdrawal_krw:withdrawal,shortfall_krw:shortfall,spendable_krw:spendable,pension_remaining_krw:pension,debt_remaining_krw:debt,net_worth_krw:net,nominal_factor:nominalFactor})
 }
 const emergency=p.assets.filter(a=>a.asset_class==='cash'&&a.wrapper==='general'&&p.buckets.some(b=>b.id===a.bucket_id&&b.purpose==='emergency')).reduce((n,a)=>n+a.value_krw,0)
 const assets=p.assets.reduce((n,a)=>n+a.value_krw,0)
 return {age,assets_krw:assets,net_worth_krw:assets-p.debt_krw,financial_krw:financial,home_krw:home,pension_krw:initialPension,emergency_krw:emergency,emergency_months:p.current_essential_monthly_krw?emergency/p.current_essential_monthly_krw:null,rows,shortfall_total_krw:rows.reduce((n,r)=>safe(n+r.shortfall_krw),0),first_shortfall_age:rows.find(r=>r.shortfall_krw>0)?.age??null,first_public_year:rows.find(r=>r.public_krw>0)?.year??null,bridge_years:rows.filter(r=>r.bridge).length,monthly_net_krw:p.current_income_monthly_krw-p.current_spending_monthly_krw}
}
