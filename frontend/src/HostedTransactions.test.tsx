// @vitest-environment jsdom
import {cleanup,fireEvent,render,screen,waitFor} from '@testing-library/react'
import {afterEach,expect,test,vi} from 'vitest'
import HostedTransactions from './HostedTransactions'
import {api} from './hostedApi'
vi.mock('./hostedApi',()=>({api:vi.fn(),errorMessage:()=> '합성 오류'}))
afterEach(()=>{cleanup();vi.clearAllMocks()})
const workspace={version:2,as_of:'2026-12-20',accounts:[{id:'account',name:'합성 계좌'}],assets:[{id:'cash',name:'합성 현금',account_id:'account',currency:'KRW',minor_value:600},{id:'stock',name:'합성 주식',account_id:'account',currency:'KRW',minor_value:100}],liabilities:[],journal:[]}
const result={positions:[],cash:{cash:620},liability_balances:{},realized_gain_known_krw:0,fees_krw:0,missing_cost_basis_assets:[],warnings:[],rows:[],differences:[],gaps:[],income_tax_events:[],ledger_effect:{mode:'transactions',changes:[{before:600,after:620}],notes:['합성 영향']},source_note:'합성 사용자 기록'}
function mock(){let revision='r1';vi.mocked(api).mockImplementation(async(url,method,data)=>{
 if(url==='/transactions/options')return {ledger_revision:revision,workspace,cash_asset_ids:['cash'],opening_note:'수량을 추정하지 않습니다.',historical_income_forecast_note:'과거 소득은 미래에 가산하지 않습니다.',tax_slots:[]}
 if(url==='/transactions/history')return {entries:[]}
 if(url==='/transactions/preview')return {digest:'a'.repeat(64),result,previous_result:null,change_counts:{added:1,edited:0,voided:0,opening_changed:false},plan:(data as {plan:unknown}).plan}
 if(url==='/transactions/commit')return {revision:'saved',ledger_applied:true}
 return {revision:null,ledger_revision:revision,plan:null,result:null,ledger_changed:false,pruned_count:0,history_max_entries:20,history_retention_days:180}
 });return {advance:()=>{revision='r2'}}}
test('opening quantities are blank and transaction apply needs a preview and explicit basis',async()=>{
 mock();render(<HostedTransactions active/>);await screen.findByLabelText('초기일')
 expect((screen.getByLabelText('초기 수량 (예적금은 원금 통화 단위)') as HTMLInputElement).value).toBe('')
 expect(screen.queryByRole('button',{name:'미리보기한 변경 확정·백업'})).toBeNull()
 fireEvent.change(screen.getByLabelText('거래 유형'),{target:{value:'deposit'}})
 fireEvent.change(screen.getByLabelText('거래 현금 계좌·통화'),{target:{value:'cash'}})
 fireEvent.change(screen.getByLabelText('거래 금액 / 원금'),{target:{value:'20'}})
 expect((screen.getByRole('button',{name:'거래 변경 미리보기'}) as HTMLButtonElement).disabled).toBe(true)
 fireEvent.submit(screen.getByRole('button',{name:'거래 초안에 반영'}).closest('form')!)
 fireEvent.click(screen.getByRole('button',{name:'거래 변경 미리보기'}))
 const commit=await screen.findByRole('button',{name:'미리보기한 변경 확정·백업'})
 expect((commit as HTMLButtonElement).disabled).toBe(true)
 fireEvent.click(screen.getByLabelText('초기일 직전 수량·현금·부채를 확인했습니다.'))
 fireEvent.change(screen.getByLabelText('장부 평가액 반영 기준'),{target:{value:'transactions'}})
 expect(screen.queryByRole('button',{name:'미리보기한 변경 확정·백업'})).toBeNull()
 fireEvent.click(screen.getByRole('button',{name:'거래 변경 미리보기'}))
 fireEvent.click(await screen.findByRole('button',{name:'미리보기한 변경 확정·백업'}))
 await waitFor(()=>expect(vi.mocked(api).mock.calls.find(([url])=>url==='/transactions/commit')?.[2]).toMatchObject({ledger_revision:'r1',expected_digest:'a'.repeat(64),plan:{valuation_choice:'transactions',trades:[{kind:'deposit',amount_minor:20,account_id:'account',quantity:null}]}}))
})
test('dirty reactivation preserves quantities and original revision, blocking stale confirmation',async()=>{
 const source=mock();const view=render(<HostedTransactions active/>);await screen.findByLabelText('초기일')
 fireEvent.change(screen.getByLabelText('초기 수량 (예적금은 원금 통화 단위)'),{target:{value:'3'}})
 source.advance();view.rerender(<HostedTransactions active={false}/>);view.rerender(<HostedTransactions active/>)
 await screen.findByRole('alert')
 expect((screen.getByLabelText('초기 수량 (예적금은 원금 통화 단위)') as HTMLInputElement).value).toBe('3')
 expect((screen.getByRole('button',{name:'거래 변경 미리보기'}) as HTMLButtonElement).disabled).toBe(true)
 expect(screen.getByText(/장부 리비전 r1/)).toBeTruthy()
})

test('explicit discard reload escapes dirty preservation and advances the baseline',async()=>{
 const source=mock();render(<HostedTransactions active/>);await screen.findByLabelText('초기일')
 fireEvent.change(screen.getByLabelText('초기 수량 (예적금은 원금 통화 단위)'),{target:{value:'3'}})
 source.advance();const confirm=vi.spyOn(window,'confirm').mockReturnValue(true)
 fireEvent.click(screen.getByRole('button',{name:'거래·장부 다시 읽기'}))
 await screen.findByText(/장부 리비전 r2/)
 expect((screen.getByLabelText('초기 수량 (예적금은 원금 통화 단위)') as HTMLInputElement).value).toBe('')
 confirm.mockRestore()
})

test('transaction pagination keeps every record accessible after the first 200',async()=>{
 mock();const original=vi.mocked(api).getMockImplementation()!
 vi.mocked(api).mockImplementation(async(url,method,data)=>{const value=await original(url,method,data);if(url==='/transactions'){const state=value as {plan:unknown};state.plan={version:1,opening_date:'2026-01-01',as_of:'2026-12-20',cash:[{cash_asset_id:'cash',balance_minor:600}],positions:[],marks:[],liability_balances:{},opening_balances_confirmed:true,allow_backdated_gaps:false,valuation_choice:'manual',trades:Array.from({length:201},(_,i)=>({id:String(i),kind:'deposit',account_id:'account',cash_asset_id:'cash',asset_id:null,liability_id:null,to_cash_asset_id:null,traded_on:'2026-02-01',quantity:null,unit_price:null,amount_minor:i+1,currency:'KRW',fee_minor:0,tax_minor:0,interest_minor:0,memo:null,source:'manual',voided:false,journal_ids:[],quote:null}))}}return value})
 render(<HostedTransactions active/>);await screen.findByLabelText('초기일')
 expect(screen.getAllByRole('button',{name:'수정',exact:true})).toHaveLength(200)
 fireEvent.click(screen.getByRole('button',{name:'다음 거래 페이지'}))
 expect(screen.getAllByRole('button',{name:'수정',exact:true})).toHaveLength(1)
 fireEvent.click(screen.getByRole('button',{name:'수정',exact:true}))
 expect((screen.getByLabelText('거래 금액 / 원금') as HTMLInputElement).value).toBe('201')
})
