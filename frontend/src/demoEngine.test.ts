import {expect,test} from 'vitest'
import {createDemoProfile} from './demoProfile'
import {calculateDemo} from './demoEngine'
test('synthetic assets, current essential denominator and next full year are separated',()=>{
 const p=createDemoProfile(),r=calculateDemo(p)
 expect(r.assets_krw).toBe(620000000);expect(r.net_worth_krw).toBe(570000000)
 expect(r.financial_krw).toBe(220000000);expect(r.pension_krw).toBe(100000000);expect(r.home_krw).toBe(300000000)
 expect(r.emergency_months).toBe(12)
 expect(r.rows[0]).toMatchObject({year:2027,age:43,spendable_krw:226000000,pension_remaining_krw:100000000,debt_remaining_krw:50000000})
 expect(r.rows[0].nominal_factor).toBeCloseTo(1.02)
})
test('retirement reserves debt once and private payout is not double-counted',()=>{
 const r=calculateDemo(createDemoProfile()),first=r.rows.find(y=>y.age===62)!,prior=r.rows.find(y=>y.age===61)!
 expect(first).toMatchObject({retired:true,bridge:true,debt_remaining_krw:0,private_krw:4800000,work_krw:9600000,spendable_krw:262400000})
 expect(prior.net_worth_krw-first.net_worth_krw).toBe(first.spending_krw-first.work_krw)
 expect(r.rows.find(y=>y.age===65)?.public_krw).toBe(21600000)
 expect(r.rows.find(y=>y.age===65)?.spouse_public_krw).toBe(0)
 expect(r.rows.find(y=>y.age===67)?.spouse_public_krw).toBe(14400000)
})
test('private annuity is capped by recorded account capital',()=>{
 const p=createDemoProfile();p.assets.find(a=>a.wrapper==='pension')!.value_krw=6000000
 const r=calculateDemo(p)
 expect(r.rows.find(y=>y.age===62)?.private_krw).toBe(4800000)
 expect(r.rows.find(y=>y.age===63)?.private_krw).toBe(1200000)
 expect(r.rows.find(y=>y.age===64)?.private_krw).toBe(0)
 expect(r.rows.every(y=>y.pension_remaining_krw>=0)).toBe(true)
})
test('early retirement exposes a shortfall while home and pension still leave positive net worth',()=>{
 const p=createDemoProfile();p.retirement_age=50
 const r=calculateDemo(p),first=r.rows.find(y=>y.shortfall_krw>0)!
 expect(r.first_shortfall_age).toBe(58);expect(first.spendable_krw).toBe(0);expect(first.net_worth_krw).toBeGreaterThan(0)
 expect(r.shortfall_total_krw).toBeGreaterThan(0)
 expect(r.rows.every(y=>y.spendable_krw>=0)).toBe(true)
})
test('zero current essential cost stays unknown and nominal output remains bounded',()=>{
 const p=createDemoProfile();p.current_essential_monthly_krw=0
 expect(calculateDemo(p).emergency_months).toBeNull()
 p.current_spending_monthly_krw=1;p.current_essential_monthly_krw=2
 expect(()=>calculateDemo(p)).toThrow('필수지출')
 p.current_spending_monthly_krw=3200000;p.current_essential_monthly_krw=2500000;p.nominal_return_bps=1001
 expect(()=>calculateDemo(p)).toThrow('수익률')
})
test('wrapper changes affect spendable capital and profile reset creates independent objects',()=>{
 const p=createDemoProfile();p.assets[1].wrapper='pension'
 expect(calculateDemo(p).financial_krw).toBe(100000000)
 const fresh=createDemoProfile();expect(fresh.assets[1].wrapper).toBe('general')
 p.buckets[0].target_krw=1;expect(fresh.buckets[0].target_krw).toBe(15000000)
})

test('either spouse loss applies the stated survivor factor; a single household stays full',()=>{
 const p=createDemoProfile();p.spouse_end_age=60
 expect(calculateDemo(p).rows.find(r=>r.age===63)?.spending_krw).toBe(25200000)
 p.spouse_enabled=false
 expect(calculateDemo(p).rows.find(r=>r.age===63)?.spending_krw).toBe(36000000)
 p.spouse_enabled=true;p.spouse_end_age=95;p.end_age=60
 expect(calculateDemo(p).rows.find(r=>r.age===63)?.spending_krw).toBe(25200000)
})
test('restricted pension cash is excluded from emergency coverage',()=>{
 const p=createDemoProfile();p.assets.find(a=>a.asset_class==='cash')!.wrapper='pension'
 expect(calculateDemo(p).emergency_krw).toBe(0)
 expect(calculateDemo(p).emergency_months).toBe(0)
})
