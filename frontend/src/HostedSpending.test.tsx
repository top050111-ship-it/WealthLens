// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import HostedSpending from './HostedSpending'
import { api } from './hostedApi'
import { downloadJson } from './download'
vi.mock('./hostedApi',()=>({api:vi.fn()}))
vi.mock('./download',()=>({downloadJson:vi.fn()}))
const assumptions={id:'synthetic',version:'v1',inflation_bps:200}
const person={birth_year:1964,retirement_age:60,end_age:95,death_age_scenario:null}
const options={income_revision:'income',workspace_revision:null,household:{as_of:'2024-01-01',self_person:person,spouse:null,inflation_bps:300,streams:[]},workspace:null,assumption_set:assumptions,proposals:[],catalog_status:'missing_catalog'}
afterEach(()=>{cleanup();vi.clearAllMocks();vi.restoreAllMocks()})
function mock(){vi.mocked(api).mockImplementation(async(url,method,data)=>{
 if(url==='/spending-plan/options')return options
 if(method==='PUT')return {revision:'saved',plan:(data as {plan:unknown}).plan}
 return {revision:null,plan:null}
})}
test('P2 owns household and edits remain local until explicit save',async()=>{
 mock();render(<HostedSpending/>);await screen.findByLabelText('은퇴 초기 월 생활비 총액 (만원)')
 expect(screen.queryByLabelText('본인 생년')).toBeNull()
 expect((screen.getByLabelText('은퇴 초기 월 생활비 총액 (만원)') as HTMLInputElement).value).toBe('')
 fireEvent.change(screen.getByLabelText('은퇴 초기 월 생활비 총액 (만원)'),{target:{value:'123'}})
 fireEvent.change(screen.getByLabelText('생활비 곡선'),{target:{value:'flat'}})
 expect(vi.mocked(api).mock.calls.some(([,method])=>method==='PUT')).toBe(false)
 fireEvent.click(screen.getByRole('button',{name:'지출 계획 저장'}))
 await screen.findByText('지출 계획을 저장했습니다.')
 const body=vi.mocked(api).mock.calls.find(([,method])=>method==='PUT')![2] as {plan:Record<string,unknown>}
 expect(body.plan.income_revision).toBe('income')
 expect(body.plan).not.toHaveProperty('self_person')
 expect(body.plan.living).toMatchObject({monthly_total_krw:1230000,shape:'flat'})
 expect(body.plan.inflation_override_bps).toBeNull()
})
test('medical insurance uses nullable booleans and event inputs keep month timing',async()=>{
 mock();render(<HostedSpending/>);await screen.findByLabelText('실손보험 유무')
 fireEvent.change(screen.getByLabelText('실손보험 유무'),{target:{value:'false'}})
 fireEvent.click(screen.getByRole('button',{name:'자녀 추가'}))
 fireEvent.click(screen.getByRole('button',{name:'목돈 이벤트 추가'}))
 fireEvent.click(screen.getByRole('button',{name:'지출 계획 저장'}))
 await screen.findByText('지출 계획을 저장했습니다.')
 const body=vi.mocked(api).mock.calls.find(([,method])=>method==='PUT')![2] as {plan:{health:{medical_insurance:unknown},events:{month:number}[],children:Record<string,unknown>[]}}
 expect(body.plan.health.medical_insurance).toBe(false)
 expect(body.plan.events[0].month).toBe(1)
 expect(body.plan.children[0]).not.toHaveProperty('name')
})
test('unsupported saved schema retains raw export recovery without draft overwrite',async()=>{
 vi.mocked(api).mockImplementation(async(url)=>{
  if(url==='/spending-plan/options')return options
  if(url==='/spending-plan')throw new Error('지원하지 않는 지출 문서')
  return {revision:'r',plan:{version:2,opaque:'synthetic'}}
 })
 render(<HostedSpending/>);await screen.findByRole('alert')
 fireEvent.click(screen.getByRole('button',{name:'지출 원본 복구용 내보내기'}))
 await waitFor(()=>expect(downloadJson).toHaveBeenCalled())
 expect(JSON.parse(vi.mocked(downloadJson).mock.calls[0][1]).plan.version).toBe(2)
})
