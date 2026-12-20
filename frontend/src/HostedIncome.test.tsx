// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import HostedIncome from './HostedIncome'
import { api } from './hostedApi'
import { downloadJson } from './download'
vi.mock('./download',()=>({downloadJson:vi.fn()}))
vi.mock('./hostedApi',()=>({api:vi.fn()}))
const person={birth_year:1969,retirement_age:55,end_age:95,death_age_scenario:null,survivor_reduction_bps:null}
const plan={version:1,as_of:'2024-01-01',self_person:person,spouse:{...person,birth_year:1971},inflation_bps:200,freeze_current_policy:false,streams:[]}
afterEach(()=>{cleanup();vi.clearAllMocks()})
function mock(){vi.mocked(api).mockImplementation(async(url,method,data)=>{
 if(url==='/workspace')return {revision:'ledger',workspace:{accounts:[{id:'a',name:'합성 IRP',wrapper_type:'irp'}],assets:[]}}
 if(url==='/income-plan/preview')return {workspace_revision:'ledger',analysis:{precision:'생년 기준 연도별 근사',rule_status:'needs_rule',pretax:true,warnings:[],streams:[],constraints:[],timeline:[{year:2024,self_age:55,spouse_age:53,composition_krw:{national:0,basic:0,db:0,dc:0,irp:0,personal:0,isa:0,housing:0,work:0},known_annual_income_krw:0,known_cash_inflow_krw:0,asset_withdrawal_target_krw:0,annual_income_krw:0,unknown_stream_ids:[],retired:true,income_gap:true,potential_gap:false}]}}
 if(method==='PUT')return {revision:'next',plan:(data as {plan:object}).plan}
 return {revision:'r',plan}
})}
test('household changes stay local until save and spouse planning defaults visible',async()=>{
 mock();render(<HostedIncome/>);await screen.findByDisplayValue('1969')
 expect((screen.getByLabelText('배우자 함께 계획') as HTMLInputElement).checked).toBe(true)
 fireEvent.change(screen.getByLabelText('본인 생년'),{target:{value:'1970'}})
 expect(screen.getByText(/소득원 · 저장되지 않은 변경/)).toBeTruthy()
 expect(vi.mocked(api).mock.calls.some(([,method])=>method==='PUT')).toBe(false)
 fireEvent.click(screen.getByRole('button',{name:'소득원 계획 저장'}))
 await screen.findByText('가구·소득원 계획을 저장했습니다.')
 const body=vi.mocked(api).mock.calls.find(([,method])=>method==='PUT')![2] as {plan:typeof plan}
 expect(body.plan.self_person.birth_year).toBe(1970)
})
test('linked IRP has withdrawal target fields and does not collect duplicate monthly income',async()=>{
 mock();render(<HostedIncome/>);await screen.findByDisplayValue('1969')
 fireEvent.click(screen.getByRole('button',{name:'IRP 추가'}))
 await screen.findByLabelText('장부 계좌 연결 1')
 expect(screen.queryByLabelText('월 수령액·근로소득 1')).toBeNull()
 expect(screen.getByLabelText('연간 수령 목표액 1')).toBeTruthy()
 expect(screen.getByRole('combobox',{name:'수급 예상 1'})).toBeTruthy()
 expect((screen.getByLabelText('사용 1') as HTMLInputElement).checked).toBe(false)
})
test('bridge table labels an income gap explicitly without inventing pension income',async()=>{
 mock();render(<HostedIncome/>);await screen.findByDisplayValue('1969')
 fireEvent.click(screen.getByRole('button',{name:'소득·브릿지 미리보기'}))
 await screen.findByRole('table',{name:'연도별 소득과 브릿지'})
 expect(screen.getByText(/소득 공백 · 자산 인출 P4/)).toBeTruthy()
 expect(screen.getByText(/세전 · needs_rule/)).toBeTruthy()
 await waitFor(()=>expect(vi.mocked(api).mock.calls.some(([url])=>url==='/income-plan/preview')).toBe(true))
})


test('unsupported stored plans retain an enabled raw export recovery path',async()=>{
 vi.mocked(api).mockImplementation(async(url)=>{if(url==='/income-plan')throw new Error('지원하지 않는 버전');if(url==='/workspace')return {revision:null,workspace:null};return {revision:'r',plan:{version:2,opaque:'synthetic'},metadata:{schema_version:2}}})
 render(<HostedIncome/>)
 await screen.findByText('지원하지 않는 버전')
 const recover=screen.getByRole('button',{name:'저장 원본 소득원 내보내기'})
 expect((recover as HTMLButtonElement).disabled).toBe(false)
 fireEvent.click(recover)
 await waitFor(()=>expect(downloadJson).toHaveBeenCalled())
 expect(JSON.parse(vi.mocked(downloadJson).mock.calls.at(-1)![1]).plan.version).toBe(2)
})
