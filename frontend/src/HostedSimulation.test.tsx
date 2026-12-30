// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import HostedSimulation from './HostedSimulation'
import { api } from './hostedApi'
import { requestJson } from './http'
import { setLanguage } from './i18n'
vi.mock('./hostedApi',()=>({api:vi.fn()}))
vi.mock('./download',()=>({downloadJson:vi.fn()}))
afterEach(()=>{cleanup();vi.clearAllMocks();vi.unstubAllGlobals();setLanguage('ko')})
test('v2 source compilation is explicit and does not enqueue until requested',async()=>{
 vi.mocked(api).mockImplementation(async(url)=>{
  if(url==='/forecasts')return [{id:'old',state:'completed',input_version:'1'}]
  if(url==='/simulation/options')return {ledger_revision:'l',income_revision:'i',spending_revision:'s',as_of:'2024-01-01',assumption_version:'synthetic'}
  return {plan:{version:2,engine_version:3,cells:[],markets:[],flows:[],events:[],provenance:{}}}
 })
 render(<HostedSimulation/>);await screen.findByText(/synthetic/)
 expect(screen.queryByRole('button',{name:/old/})).toBeNull()
 fireEvent.click(screen.getByRole('button',{name:'저장 원본으로 셀 입력 만들기'}))
 await waitFor(()=>expect((screen.getByLabelText('통합 시나리오 JSON') as HTMLTextAreaElement).value).toContain('"version": 2'))
 expect(vi.mocked(api).mock.calls.some(([url,method])=>url==='/forecasts'&&method==='POST')).toBe(false)
 expect(screen.getByText(/제도·재원·취득원가가 미확인이면 세전/)).toBeTruthy()
})

test('tax setting changes require recompilation and preserve nullable insurance inputs',async()=>{
 vi.mocked(api).mockImplementation(async(url)=>{
  if(url==='/forecasts')return []
  if(url==='/simulation/options')return {ledger_revision:'l',income_revision:'i',spending_revision:'s',as_of:'2024-01-01',assumption_version:'synthetic'}
  return {plan:{version:2,engine_version:4,cells:[],markets:[],flows:[],events:[],provenance:{}}}
 })
 render(<HostedSimulation/>);await screen.findByText(/synthetic/)
 fireEvent.change(screen.getByLabelText('퇴직 후 건강보험 계획'),{target:{value:'dependent'}})
 expect(screen.getByText(/가정 입력 변경됨/)).toBeTruthy()
 fireEvent.change(screen.getByLabelText('사업자 등록 여부'),{target:{value:'false'}})
 fireEvent.click(screen.getByRole('button',{name:'저장 원본으로 셀 입력 만들기'}))
 await waitFor(()=>expect(screen.queryByText(/가정 입력 변경됨/)).toBeNull())
 const sent=vi.mocked(api).mock.calls.find(([url])=>url==='/simulation/compile')![2] as {tax:{health:{business_registered:unknown,property_tax_base_krw:unknown,after_retirement:string}}}
 expect(sent.tax.health.business_registered).toBe(false)
 expect(sent.tax.health.property_tax_base_krw).toBeNull()
 expect(sent.tax.health.after_retirement).toBe('dependent')
})

test('contribution overrides are explicit and settings changes require recompilation',async()=>{
 vi.mocked(api).mockImplementation(async(url)=>{
  if(url==='/forecasts')return []
  if(url==='/simulation/options')return {ledger_revision:'l',income_revision:'i',spending_revision:'s',as_of:'2024-01-01',assumption_version:'synthetic',accounts:[{id:'a',name:'합성',wrapper:'pension'}],asset_classes:['cash']}
  return {plan:{version:2,engine_version:5,cells:[],markets:[],flows:[],events:[],provenance:{}}}
 })
 render(<HostedSimulation/>);await screen.findByText(/synthetic/)
 fireEvent.change(screen.getByLabelText('적립 배분 방식'),{target:{value:'account'}})
 fireEvent.change(screen.getByLabelText('합성 · pension 월 적립 (원)'),{target:{value:'0'}})
 fireEvent.click(screen.getByRole('button',{name:'저장 원본으로 셀 입력 만들기'}))
 await waitFor(()=>expect((screen.getByLabelText('통합 시나리오 JSON') as HTMLTextAreaElement).value).toContain('"version": 2'))
 expect(vi.mocked(api).mock.calls.find(([url])=>url==='/simulation/compile')![2]).toMatchObject({account_contributions:{a:0}})
 fireEvent.change(screen.getByLabelText('분석 종료 나이'),{target:{value:'100'}})
 expect((screen.getByRole('button',{name:'통합 시뮬레이션 실행·저장'}) as HTMLButtonElement).disabled).toBe(true)
})

test('stale deposit reconciliation error reaches the user through the HTTP path',async()=>{
 const detail='예적금 평가일 이후 납입·만기가 지났거나 초회 납입이 평가액에 미반영되었습니다. 실제 납입·수령 내역과 평가액을 확인해 장부를 갱신하세요. (자산 ID: synthetic-id)'
 vi.stubGlobal('fetch',async()=>Response.json({detail},{status:422}))
 vi.mocked(api).mockImplementation(async(url)=>{
  if(url==='/forecasts')return []
  if(url==='/simulation/options')return {ledger_revision:'l',income_revision:'i',spending_revision:'s',as_of:'2024-01-01',assumption_version:'synthetic'}
  return await requestJson('/api/v1/simulation/compile','POST',{})
 })
 setLanguage('en')
 render(<HostedSimulation/>);await screen.findByText(/synthetic/)
 fireEvent.click(screen.getByRole('button',{name:'Build cell inputs from saved sources'}))
 const alert=await screen.findByRole('alert')
 expect(alert.textContent).toContain('Verify actual payments and proceeds and update the ledger valuation. (Asset ID: synthetic-id)')
})
