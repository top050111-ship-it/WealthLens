// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import HostedSimulation from './HostedSimulation'
import { api } from './hostedApi'
vi.mock('./hostedApi',()=>({api:vi.fn()}))
vi.mock('./download',()=>({downloadJson:vi.fn()}))
afterEach(()=>{cleanup();vi.clearAllMocks()})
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
 expect(screen.getByText(/단계1 결과는 세전/)).toBeTruthy()
})
