// @vitest-environment jsdom
import {cleanup,fireEvent,render,screen,waitFor} from '@testing-library/react'
import {afterEach,expect,test,vi} from 'vitest'
import HostedReview from './HostedReview'
import {api} from './hostedApi'
vi.mock('./hostedApi',()=>({api:vi.fn(),errorMessage:()=> '합성 오류'}))
afterEach(()=>{cleanup();vi.clearAllMocks()})
const settings={version:1,single_warn_bps:2500,single_check_bps:5000,theme_warn_bps:4000,theme_check_bps:6000,emergency_min_months:3,emergency_normal_months:6,stale_warn_days:30,stale_check_days:60,current_essential_monthly_krw:null,emergency_bucket_ids:[],security_ids:{},theme_tags:{},bucket_monthly_contributions:{}}
const report={ledger_schema_version:2,assets:[],ledger_revision:'ledger',settings_revision:null,last_saved_at:'2026-12-20',as_of:'2026-12-20',evaluated_at:'2026-12-20',notice:'일반 정보',signal_count:0,input_required_count:1,summary:{known_assets_krw:100,total_debt_krw:0,net_worth_krw:100,buckets:[]},analysis:{liquid_financial_assets_krw:100,retirement_spendable_assets_krw:100},allocation_krw:{cash:100},snapshots:{entries:[]},rules:[{key:'protection',title:'예금자보호',level:'점검 필요',status:'needs_input',as_of:'2026-12-20',message:'확인해 보세요',evidence:{status:'needs_rule',limit_krw:null}}]}
test('dashboard distinguishes evaluated signals from missing rules and saves explicit current expense',async()=>{
 vi.mocked(api).mockImplementation(async url=>url==='/review/report'?report:{revision:null,settings})
 render(<HostedReview active={true}/>);await screen.findByText(/평가 가능한 규칙 기준/)
 expect(screen.getByText('공식 규칙 확인 필요')).toBeTruthy()
 expect((screen.getByLabelText('현재 월 필수지출 (원)') as HTMLInputElement).value).toBe('')
 fireEvent.change(screen.getByLabelText('현재 월 필수지출 (원)'),{target:{value:'123'}})
 fireEvent.click(screen.getByRole('button',{name:'점검 설정 저장·재평가'}))
 await waitFor(()=>expect(vi.mocked(api).mock.calls.find(([,method])=>method==='PUT')?.[2]).toMatchObject({revision:null,settings:{current_essential_monthly_krw:123}}))
})

test('theme entry keeps comma-separated input and malformed advanced JSON cannot crash or save',async()=>{
 vi.mocked(api).mockImplementation(async url=>url==='/review/report'?{...report,assets:[{id:'a',name:'합성주식',type:'equity',value_krw:100}]}:{revision:null,settings})
 render(<HostedReview active={true}/>);await screen.findByLabelText('합성주식 테마 태그')
 fireEvent.change(screen.getByLabelText('합성주식 테마 태그'),{target:{value:'테마1,테마2'}})
 expect((screen.getByLabelText('합성주식 테마 태그') as HTMLInputElement).value).toBe('테마1,테마2')
 fireEvent.click(screen.getByRole('button',{name:'점검 설정 저장·재평가'}))
 await waitFor(()=>expect(vi.mocked(api).mock.calls.find(([,method])=>method==='PUT')?.[2]).toMatchObject({settings:{theme_tags:{a:['테마1','테마2']}}}))
 fireEvent.change(screen.getByLabelText('종목 식별·테마·버킷 월 적립 JSON'),{target:{value:'{"security_ids":null}'}})
 expect(screen.getByRole('alert').textContent).toContain('고급 입력 JSON')
 expect((screen.getByRole('button',{name:'점검 설정 저장·재평가'}) as HTMLButtonElement).disabled).toBe(true)
})

test('reactivation refreshes stored financial results while preserving an unsaved settings draft',async()=>{
 let reads=0
 vi.mocked(api).mockImplementation(async url=>url==='/review/report'?{...report,summary:{...report.summary,net_worth_krw:++reads===1?100:200}}:{revision:'settings',settings})
 const view=render(<HostedReview active={true}/>);await screen.findByLabelText('현재 월 필수지출 (원)')
 fireEvent.change(screen.getByLabelText('현재 월 필수지출 (원)'),{target:{value:'321'}})
 view.rerender(<HostedReview active={false}/>)
 view.rerender(<HostedReview active={true}/>)
 await waitFor(()=>expect(screen.getByText(/순자산 200원/)).toBeTruthy())
 expect((screen.getByLabelText('현재 월 필수지출 (원)') as HTMLInputElement).value).toBe('321')
 expect(vi.mocked(api).mock.calls.filter(([url])=>url==='/review/settings')).toHaveLength(1)
})
