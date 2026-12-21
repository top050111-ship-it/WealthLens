// @vitest-environment jsdom
import {cleanup,fireEvent,render,screen} from '@testing-library/react'
import {afterEach,expect,test,vi} from 'vitest'
import TransactionCsv from './TransactionCsv'
import {decodeTransactionCsv,transactionCsvLimit} from './transactionCsv'
import {blankTransactions,type TxOptions,type TxSaved} from './p6Types'
import {api} from './hostedApi'
vi.mock('./hostedApi',()=>({api:vi.fn(),errorMessage:()=> '합성 오류'}))
afterEach(()=>{cleanup();vi.clearAllMocks()})
test('strict CSV decoder rejects EUC-KR, replacement characters and oversized bytes',()=>{
 expect(()=>decodeTransactionCsv(new Uint8Array([0xb0,0xa1]).buffer)).toThrow('UTF-8')
 expect(()=>decodeTransactionCsv(new TextEncoder().encode('bad\uFFFD').buffer)).toThrow('손상')
 expect(()=>decodeTransactionCsv(new ArrayBuffer(transactionCsvLimit+1))).toThrow('8MiB')
 expect(decodeTransactionCsv(new TextEncoder().encode('\uFEFFid,memo\r\n합성,기록\r\n').buffer)).toContain('합성')
})
const opts={workspace:{as_of:'2026-12-20',assets:[],liabilities:[]},cash_asset_ids:[]} as unknown as TxOptions
const plan=blankTransactions(opts)
const saved={revision:null,ledger_revision:'ledger'} as TxSaved
function choose(){const file=new File(['synthetic'],'synthetic.csv',{type:'text/csv'});Object.defineProperty(file,'arrayBuffer',{value:async()=>new TextEncoder().encode('synthetic').buffer});fireEvent.change(screen.getByLabelText('거래 CSV'),{target:{files:[file]}})}
test('CSV row errors stay visible and block applying any failed import',async()=>{
 vi.mocked(api).mockResolvedValue({report:{rows:3,accepted:1,duplicates:[{line:3,reason:'중복'}],errors:[{line:4,reason:'수량 오류'}]},preview:null,can_import:false,backup_note:'확정 전 백업'})
 const apply=vi.fn();render(<TransactionCsv active plan={plan} saved={saved} disabled={false} apply={apply} onBusy={()=>{}}/>);choose()
 const preview=screen.getByRole('button',{name:'거래 CSV 검증·미리보기'})
 await vi.waitFor(()=>expect((preview as HTMLButtonElement).disabled).toBe(false));fireEvent.click(preview)
 await screen.findByText('행 4: 수량 오류')
 expect((screen.getByRole('button',{name:'중복 제외한 CSV를 거래 초안에 반영'}) as HTMLButtonElement).disabled).toBe(true)
 expect(apply).not.toHaveBeenCalled()
})
test('CSV preview is invalidated if the base draft changes before its response',async()=>{
 let finish:(value:unknown)=>void=()=>{}
 vi.mocked(api).mockImplementation(()=>new Promise(resolve=>{finish=resolve}))
 const view=render(<TransactionCsv active plan={plan} saved={saved} disabled={false} apply={()=>{}} onBusy={()=>{}}/>);choose()
 const preview=screen.getByRole('button',{name:'거래 CSV 검증·미리보기'});await vi.waitFor(()=>expect((preview as HTMLButtonElement).disabled).toBe(false));fireEvent.click(preview)
 view.rerender(<TransactionCsv active plan={{...plan,as_of:'2026-12-19'}} saved={saved} disabled={false} apply={()=>{}} onBusy={()=>{}}/>)
 finish({report:{rows:1,accepted:1,duplicates:[],errors:[]},preview:{plan},can_import:true,backup_note:'과거 결과'})
 await vi.waitFor(()=>expect((preview as HTMLButtonElement).disabled).toBe(false))
 expect(screen.queryByText('과거 결과')).toBeNull()
})
