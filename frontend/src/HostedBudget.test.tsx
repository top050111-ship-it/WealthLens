// @vitest-environment jsdom
import {cleanup,fireEvent,render,screen,waitFor} from '@testing-library/react'
import {afterEach,expect,test,vi} from 'vitest'
import HostedBudget from './HostedBudget'
import {api} from './hostedApi'
vi.mock('./hostedApi',()=>({api:vi.fn(),errorMessage:()=> '합성 오류'}))
afterEach(()=>{cleanup();vi.clearAllMocks()})
const plan={version:1,categories:[{id:'category',name:'합성 필수',essential:true}],budgets:[{month:'2026-11',category_id:'category',amount_krw:200}],actuals:[],recurring:[],months:[{month:'2026-11',complete:true}]}
const analysis={months:[{month:'2026-11',complete:false,recorded_complete:false,coherent:true,income_krw:null,spending_krw:100,known_spending_subtotal_krw:100,net_inflow_krw:null,savings_rate:null,essential_krw:null,budget_krw:200,bucket_saving_krw:0,categories:[]}],recurring:[],monthly_fixed_krw:0,issues:[],assumptions:'합성 환산',cashflow_note:'합성 실제 범위'}
function mock(){let revision='r1';vi.mocked(api).mockImplementation(async(url,_method,data)=>{
 if(url==='/budgets/options')return {ledger_revision:null,transaction_revision:null,buckets:[],transactions:[],csv_headers:[],csv_template:'',budget_csv_headers:[],budget_csv_template:'',notice:'합성 연결 안내'}
 if(url==='/budgets/history')return {entries:[]}
 if(url==='/budgets/preview')return {digest:'a'.repeat(64),analysis,plan:(data as {plan:unknown}).plan}
 if(url==='/budgets/commit')return {revision:'new'}
 return {revision,ledger_revision:null,transaction_revision:null,plan:structuredClone(plan),analysis,pruned_count:0}
 });return {advance:()=>{revision='r2'}}}
test('separate form drafts stay dirty when another form is submitted',async()=>{
 mock();render(<HostedBudget active/>);await screen.findByLabelText('새 카테고리 이름')
 fireEvent.change(screen.getByLabelText('새 카테고리 이름'),{target:{value:'합성 새 분류'}})
 fireEvent.change(screen.getByLabelText('실제 금액 (KRW 원)'),{target:{value:'30'}})
 fireEvent.submit(screen.getByRole('button',{name:'카테고리 추가'}).closest('form')!)
 expect((screen.getByLabelText('실제 금액 (KRW 원)') as HTMLInputElement).value).toBe('30')
 expect((screen.getByRole('button',{name:'예산 변경 미리보기'}) as HTMLButtonElement).disabled).toBe(true)
 const confirm=vi.spyOn(window,'confirm').mockReturnValue(true)
 fireEvent.click(screen.getByRole('button',{name:'실제·고정비 편집 폼 비우기'}))
 expect((screen.getByRole('button',{name:'예산 변경 미리보기'}) as HTMLButtonElement).disabled).toBe(false)
 confirm.mockRestore()
})
test('actual edits clear month completion and savings rate is absent without income',async()=>{
 mock();render(<HostedBudget active/>);await screen.findByLabelText('예산·실제 기준 월')
 fireEvent.change(screen.getByLabelText('예산·실제 기준 월'),{target:{value:'2026-11'}})
 fireEvent.change(screen.getByLabelText('실제 카테고리 (지출만)'),{target:{value:'category'}})
 fireEvent.change(screen.getByLabelText('실제 금액 (KRW 원)'),{target:{value:'100'}})
 fireEvent.submit(screen.getByRole('button',{name:'실제 기록 추가'}).closest('form')!)
 expect((screen.getByLabelText(/2026-11 실제 기록이 빠짐없이 완료됨/) as HTMLInputElement).checked).toBe(false)
 fireEvent.click(screen.getByRole('button',{name:'예산 변경 미리보기'}))
 const confirm=await screen.findByRole('button',{name:'미리보기한 예산 변경 확정·백업'})
 expect(screen.queryByText(/^기록 기준 저축률/)).toBeNull()
 fireEvent.click(confirm)
 await waitFor(()=>expect(vi.mocked(api).mock.calls.find(([url])=>url==='/budgets/commit')?.[2]).toMatchObject({revision:'r1',expected_digest:'a'.repeat(64),plan:{months:[{month:'2026-11',complete:false}],actuals:[{flow:'expense',amount_krw:100}]}}))
})
test('stale source preserves a draft and explicit reload advances the baseline',async()=>{
 const source=mock();const view=render(<HostedBudget active/>);await screen.findByLabelText('합성 필수 이름')
 fireEvent.change(screen.getByLabelText('합성 필수 이름'),{target:{value:'합성 변경'}})
 source.advance();view.rerender(<HostedBudget active={false}/>);view.rerender(<HostedBudget active/>)
 await screen.findByRole('alert')
 expect((screen.getByLabelText('합성 변경 이름') as HTMLInputElement).value).toBe('합성 변경')
 expect((screen.getByRole('button',{name:'예산 변경 미리보기'}) as HTMLButtonElement).disabled).toBe(true)
 const confirm=vi.spyOn(window,'confirm').mockReturnValue(true)
 fireEvent.click(screen.getByRole('button',{name:'예산·원본 다시 읽기'}))
 await screen.findByText(/리비전 r2/)
 expect((screen.getByLabelText('합성 필수 이름') as HTMLInputElement).value).toBe('합성 필수')
 confirm.mockRestore()
})

test('known zero income is manually editable while expense amounts stay positive',async()=>{
 mock();render(<HostedBudget active/>);await screen.findByLabelText('현금흐름 유형')
 fireEvent.change(screen.getByLabelText('현금흐름 유형'),{target:{value:'income'}})
 const amount=screen.getByLabelText('실제 금액 (KRW 원)') as HTMLInputElement
 fireEvent.change(amount,{target:{value:'0'}})
 expect(amount.min).toBe('0');expect(amount.checkValidity()).toBe(true)
 fireEvent.submit(screen.getByRole('button',{name:'실제 기록 추가'}).closest('form')!)
 fireEvent.click(screen.getByRole('button',{name:'예산 변경 미리보기'}))
 await screen.findByRole('button',{name:'미리보기한 예산 변경 확정·백업'})
 expect(vi.mocked(api).mock.calls.find(([url])=>url==='/budgets/preview')?.[2]).toMatchObject({plan:{actuals:[{flow:'income',amount_krw:0}]}})
 expect((screen.getByLabelText('실제 금액 (KRW 원)') as HTMLInputElement).min).toBe('1')
})
test('actual pagination exposes and edits records after the first 200',async()=>{
 mock();const original=vi.mocked(api).getMockImplementation()!
 vi.mocked(api).mockImplementation(async(url,method,data)=>{const value=await original(url,method,data);if(url==='/budgets'){const state=value as {plan:typeof plan&{actuals:unknown[]}};state.plan.actuals=Array.from({length:201},(_,i)=>({id:String(i),day:'2026-11-01',flow:'expense',category_id:'category',amount_krw:i+1,transaction_id:null,bucket_id:null,memo:'합성기록'+(i+1),source:'manual'}))}return value})
 render(<HostedBudget active/>);await screen.findByLabelText('예산·실제 기준 월')
 fireEvent.change(screen.getByLabelText('예산·실제 기준 월'),{target:{value:'2026-11'}})
 expect(screen.queryByText(/합성기록201/)).toBeNull()
 fireEvent.click(screen.getByRole('button',{name:'다음 실제 페이지'}))
 expect(screen.getByText(/합성기록201/)).toBeTruthy()
 fireEvent.click(screen.getByRole('button',{name:'실제 기록 수정',exact:true}))
 expect((screen.getByLabelText('실제 금액 (KRW 원)') as HTMLInputElement).value).toBe('201')
})
