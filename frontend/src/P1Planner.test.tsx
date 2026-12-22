// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import P1Planner from './P1Planner'
import V2Editor from './V2Editor'
import type { Assumption, Analysis, Preview } from './p1Types'
import type { Workbook } from './ledgerDraft'
import { api } from './hostedApi'
vi.mock('./hostedApi',()=>({api:vi.fn()}))
vi.mock('./download',()=>({downloadJson:vi.fn()}))
const assumptions:Assumption={id:'synthetic',version:'synthetic-v1',preset:'reference',source_name:'Synthetic only',source_url:'https://example.org',as_of:'2026-12-20',reviewed_at:'2026-12-20',notes:'Synthetic data only',horizon_years:20,currency_basis:'KRW_nominal_pretax_arithmetic_total_return',costs_included:false,inflation_bps:200,sleeves:[{key:'cash',annual_return_bps:100,annual_volatility_bps:30,correlation_key:'cash'}],correlation_keys:['cash'],correlations_bps:[[10000]]}
const book:Workbook={version:2,as_of:'2026-12-20',spending_krw:null,concentration_bps:null,accounts:[{id:'a',name:'합성 계좌',institution:'합성',type:'general',wrapper_type:'general',opened:'2020-01-01'}],assets:[{id:'b',name:'합성 주식',account_id:'a',type:'equity',asset_class:'global_equity',currency:'KRW',minor_value:1000,valuation_date:'2026-12-20',classification_confidence:'needs_review'}],buckets:[],liabilities:[],deposits:[],journal:[]}
const analysis:Analysis={as_of:'2026-12-20',known_assets_krw:1000,net_worth_krw:1000,liquid_financial_assets_krw:1000,retirement_spendable_assets_krw:1000,debt_reserve_krw:0,excluded_krw:0,emergency_buffer_krw:0,needs_review_krw:1000,unclassified_warning:true,matrix_total_krw:1000,matrix:{global_equity:{general:1000}},wrappers:['general'],missing_valuations:[],rows:[]}
const preview:Preview={workspace:book,analysis,warnings:['합성 추정'],excluded:[],forecast:{version:1,paths:1000,seed:1,years:2,inflation_bps:200,rebalance:'none',assets:[{label:'합성',initial_krw:1000,monthly_saving_krw:0,annual_return_bps:100,annual_volatility_bps:30}],correlations_bps:[[10000]],cashflows:[],goal:{month:24,target_krw:0},assumption_set:assumptions,input_context:{input_mode:'quick',ledger_revision:null,ledger_as_of:'2026-12-20',excluded:[],debt_reserve_krw:0,net_worth_krw:1000,liquid_financial_assets_krw:1000,retirement_spendable_assets_krw:1000,warnings:[],tax_status:'needs_rule',cost_basis_status:'cost_basis_missing'}}}
afterEach(()=>{cleanup();vi.clearAllMocks();vi.restoreAllMocks()})
function mockApi(){vi.mocked(api).mockImplementation(async(url,_method,data)=>{if(url==='/assumptions')return {sets:[assumptions]};if(url==='/workspace/validate')return {...data,journal_conflict:false};if(url==='/planner/analyze')return {analysis};return preview})}
test('quick preset starts empty, enforces 100%, preserves detail values and never writes automatically',async()=>{
 mockApi();const onPlan=vi.fn();const copied=vi.fn();window.addEventListener('wealthlens:copy-ledger-draft',copied)
 render(<P1Planner onPlan={onPlan}/>)
 expect((screen.getByLabelText(/예시 배분 선택/) as HTMLSelectElement).value).toBe('')
 fireEvent.click(await screen.findByRole('button',{name:'전망 입력 만들기'}))
 await screen.findByText(/예시 배분을 직접 선택/)
 expect(onPlan).not.toHaveBeenCalled()
 fireEvent.change(screen.getByLabelText('금융자산 총액 (만원)'),{target:{value:'1000'}})
 fireEvent.click(screen.getByLabelText('자가·연금 포함 여부와 분모를 확인했습니다'))
 fireEvent.change(screen.getByLabelText(/예시 배분 선택/),{target:{value:'balanced'}})
 fireEvent.change(screen.getByLabelText('현금·예적금 비중 %'),{target:{value:'21'}})
 expect(screen.getByText(/비중 합계 101%/)).toBeTruthy()
 fireEvent.change(screen.getByLabelText('현금·예적금 비중 %'),{target:{value:'20'}})
 fireEvent.click(screen.getByRole('button',{name:'전망 입력 만들기'}))
 await waitFor(()=>expect(onPlan).toHaveBeenCalledOnce())
 const request=vi.mocked(api).mock.calls.find(([url])=>url==='/planner/quick')!
 expect((request[2] as {financial_total_krw:number}).financial_total_krw).toBe(10_000_000)
 expect(vi.mocked(api).mock.calls.some(([,method])=>method==='PUT')).toBe(false)
 fireEvent.click(screen.getByRole('button',{name:'상세 입력으로 바꾸기'}))
 await screen.findByRole('heading',{name:'장부 v2 상세 입력'})
 expect(screen.getByText(/합성 주식 · 확인 필요/)).toBeTruthy()
 fireEvent.click(screen.getByRole('button',{name:'분류 확인 합성 주식'}))
 expect((screen.getByLabelText(/평가액/) as HTMLInputElement).value).toBe('1,000')
 expect((screen.getByLabelText('경제적 자산군') as HTMLSelectElement).value).toBe('global_equity')
 expect(vi.mocked(api).mock.calls.some(([,method])=>method==='PUT')).toBe(false)
 window.removeEventListener('wealthlens:copy-ledger-draft',copied)
})
test('v2 editor keeps nested optional fields while confirming a classification',async()=>{
 mockApi();let submitted:Workbook|undefined
 const extended=structuredClone(book)
 ;(extended.assets[0] as unknown as Record<string,unknown>).details={security_code:'SYNTHETIC',exchange:'TEST'}
 render(<V2Editor book={extended} change={value=>{submitted=value}}/>)
 fireEvent.click(screen.getByRole('button',{name:'분류 확인 합성 주식'}))
 fireEvent.change(screen.getByLabelText('분류 상태'),{target:{value:'confirmed'}})
 fireEvent.click(screen.getByRole('button',{name:'항목을 초안에 반영'}))
 await waitFor(()=>expect(submitted).toBeDefined())
 expect(submitted?.assets[0].classification_confidence).toBe('confirmed')
 expect((submitted?.assets[0] as unknown as Record<string,unknown>).details).toEqual({security_code:'SYNTHETIC',exchange:'TEST'})
 expect(submitted?.version).toBe(2)
})
test('matrix displays all present wrappers and labels uncertain classification in text',async()=>{
 mockApi();render(<V2Editor book={book} change={vi.fn()}/>)
 fireEvent.click(screen.getByRole('button',{name:'자산군 × 계좌 매트릭스 확인'}))
 await screen.findByRole('table',{name:'자산군 × 계좌 매트릭스'})
 expect(screen.getByRole('columnheader',{name:'일반'})).toBeTruthy()
 expect(screen.getByText(/분류 확인 필요 자산이 20% 이상/)).toBeTruthy()
 expect(screen.getByText(/순자산 1,000원 · 유동 금융자산 1,000원/)).toBeTruthy()
})

test('unapplied correlation edits block preview until explicitly cancelled',async()=>{
 mockApi();render(<P1Planner onPlan={vi.fn()}/>)
 await screen.findByText('가정 편집 · synthetic-v1 · 기본값과 다른 값 표시')
 fireEvent.click(screen.getByText('가정 편집 · synthetic-v1 · 기본값과 다른 값 표시'))
 fireEvent.change(screen.getByLabelText(/상관행렬 JSON/),{target:{value:'[[9000]]'}})
 expect((screen.getByRole('button',{name:'전망 입력 만들기'}) as HTMLButtonElement).disabled).toBe(true)
 expect(screen.getByText(/상관 편집 미반영/)).toBeTruthy()
 fireEvent.click(screen.getByRole('button',{name:'상관 편집 취소'}))
 expect((screen.getByRole('button',{name:'전망 입력 만들기'}) as HTMLButtonElement).disabled).toBe(false)
})
